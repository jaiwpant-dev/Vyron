"""Alpha 0.16 Phase 1 conversation + NVIDIA brain. Mocked only."""
import json, os, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from vyron.brain.planner import BrainPlanner, _length_guidance
from vyron.brain.providers import NvidiaProvider, ProviderError
from vyron.config.settings import Settings
from vyron.setup_brain import check_report, main as setup_main, sanitize_diagnostic, validate_key
from vyron.tools.builtin import build_default_registry
from vyron.voice.tts import spoken_chat_reply

class FakeProvider:
    def __init__(self, name="Groq", replies=(), error=None):
        self.name=name; self.model="fake"; self.replies=list(replies); self.error=error; self.calls=[]
    def complete(self, system, user, **kwargs):
        self.calls.append((system,user,kwargs))
        if self.error: raise self.error
        return self.replies.pop(0)

class Phase1Tests(unittest.TestCase):
    def setUp(self): self.registry=build_default_registry()
    def test_long_typed_reply_not_capped_and_spoken_short(self):
        long_reply=("Recursion samjho bhai. "+"Detail line hai. "*120).strip()
        provider=FakeProvider(replies=[long_reply])
        planner=BrainPlanner(self.registry,[provider])
        result=planner.plan("recursion detail mein samjhao code ke saath")
        text=result.steps[0].arguments["text"]
        self.assertGreater(len(text),800); self.assertEqual(text,long_reply)
        self.assertIn("full answer",provider.calls[0][0])
        spoken=spoken_chat_reply(text)
        self.assertLess(len(spoken),260); self.assertIn("screen par",spoken)
    def test_greeting_guidance_short_identity_language(self):
        self.assertIn("short",_length_guidance("kaise ho"))
        provider=FakeProvider(replies=["Main badhiya hoon bhai, tu bata?"])
        planner=BrainPlanner(self.registry,[provider])
        result=planner.plan("bhai kya haal hai tera")
        self.assertEqual(result.language,"hi-Latn")
        self.assertIn("You are VYRON",provider.calls[0][0])
        self.assertNotIn("open_website",provider.calls[0][0])
    def test_persisted_context_summary_and_recent(self):
        persisted=[("user",f"topic {i} DSA") for i in range(14)]+[("vyron","haan bhai"),("user","wahi wala continue karo")]
        provider=FakeProvider(replies=["Haan bhai, wahi DSA wala continue karte hain."])
        planner=BrainPlanner(self.registry,[provider],context_provider=lambda:persisted)
        planner.plan("wahi wala continue karo")
        prompt=provider.calls[0][1]
        self.assertIn("Earlier in this conversation",prompt)
        self.assertIn("topic 13",prompt)
        # current duplicate appears once as final user line
        self.assertEqual(prompt.count("wahi wala continue karo"),1)
    def test_nvidia_fallback_after_groq_failure(self):
        groq=FakeProvider("Groq",error=ProviderError("Groq","quota"))
        nvidia=FakeProvider("NVIDIA",replies=["NVIDIA se jawab bhai."])
        planner=BrainPlanner(self.registry,[groq,nvidia])
        result=planner.plan("bhai kuch baat karte hain")
        self.assertIn("NVIDIA se",result.steps[0].arguments["text"])
        self.assertIn("Groq",planner.status_text()); self.assertLess(planner.status_text().index("Groq"),planner.status_text().index("NVIDIA"))
    def test_nvidia_provider_request_mocked(self):
        seen={}
        def transport(url,headers,payload,timeout):
            seen.update(url=url,headers=headers,body=json.loads(payload))
            return json.dumps({"choices":[{"message":{"content":"ok bhai"}}]}).encode()
        provider=NvidiaProvider("nvapi-testkey1234567890","meta/llama-3.3-70b-instruct",transport=transport)
        self.assertEqual(provider.complete("sys","hi",json_mode=False),"ok bhai")
        self.assertEqual(seen["url"],"https://integrate.api.nvidia.com/v1/chat/completions")
        self.assertEqual(seen["body"]["model"],"meta/llama-3.3-70b-instruct")
        self.assertNotIn("response_format",seen["body"])
    def test_defaults_order_and_model_env(self):
        self.assertEqual(Settings().brain_providers,"groq,nvidia,gemini")
        with patch.dict(os.environ,{"NVIDIA_MODEL":"custom/model"},clear=False):
            self.assertEqual(Settings.from_env(load_env_file=False).nvidia_model,"custom/model")
    def test_setup_nvidia_hidden_write_check_sanitize(self):
        key="nvapi-"+"a"*64
        self.assertEqual(validate_key(key,"NVIDIA_API_KEY"),key)
        with tempfile.TemporaryDirectory() as tmp:
            out=[]
            code=setup_main(["--nvidia"],prompt_fn=lambda:key,root=Path(tmp),out=out.append)
            self.assertEqual(code,0)
            env=(Path(tmp)/".env").read_text(); self.assertIn("NVIDIA_API_KEY="+key,env)
            self.assertNotIn(key,"\n".join(out))
            report=check_report(root=Path(tmp),cwd=Path(tmp),environ={})
            self.assertIn("NVIDIA key: present",report); self.assertNotIn(key,report)
        self.assertNotIn(key,sanitize_diagnostic("failed "+key))

if __name__=="__main__": unittest.main()
