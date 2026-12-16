"""Owner-facing finish step tests (stdlib unittest; no model calls).

Run from agent/:  .venv/bin/python -m unittest tests/test_owner_text.py -v
Added 2026-12-15 after the vs-plain-Claude benchmark found English/tool jargon, tuteo, dropped accents,
narrated tool use and glitch output in owner-facing text.
"""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
os.environ.setdefault("PURAVIDA_AGENT_ENABLED", "true")
os.environ.setdefault("OPENAI_API_KEY", "test-not-a-key")

import agent as A  # noqa: E402
from langchain.agents.middleware.types import ModelResponse  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402


class Dates(unittest.TestCase):
    def test_iso_becomes_spanish_date(self):
        self.assertEqual(A.humanize_when("2026-12-16T06:00:00-06:00"), "miércoles 16 de diciembre, 6:00 a. m.")
        self.assertEqual(A.humanize_when("2026-12-16T18:30:00-06:00"), "miércoles 16 de diciembre, 6:30 p. m.")

    def test_garbage_date_is_left_alone(self):
        self.assertEqual(A.humanize_when("mañana"), "mañana")


class Wording(unittest.TestCase):
    def test_voseo_and_accents(self):
        out = A.normalize_es("Tienes que revisar la publicacion, puedes aprobarla tambien. Dime si quieres.")
        self.assertEqual(out, "Tenés que revisar la publicación, podés aprobarla también. Decime si querés.")

    def test_capitalised_tuteo_keeps_case(self):
        self.assertTrue(A.normalize_es("Puedes verlo").startswith("Podés"))

    def test_jargon_and_labels_removed(self):
        out = A.clean_owner_text("propose_post queda en la content_queue.\naccount: studio\nscheduled_for 2026-12-16T09:00:00-06:00\nel playbook")
        for bad in ("propose_post", "content_queue", "account:", "scheduled_for", "playbook", "2026-12-16T"):
            self.assertNotIn(bad, out)
        self.assertIn("miércoles 16 de diciembre, 9:00 a. m.", out)

    def test_narration_first_paragraph_dropped_only_when_asked(self):
        text = "Voy a revisar mis archivos. Dame un momento.\n\nAcá va el plan."
        self.assertEqual(A.clean_owner_text(text, strip_narration=True), "Acá va el plan.")
        self.assertIn("Voy a revisar", A.clean_owner_text(text))

    def test_real_answer_starting_with_voy_a_is_kept_when_alone(self):
        self.assertIn("Voy a", A.clean_owner_text("Voy a necesitar el precio para completarlo.", strip_narration=True))

    def test_cjk_and_stray_token_removed(self):
        self.assertEqual(A.clean_owner_text("evalúa\n\nHola 好 mundo", strip_narration=True), "Hola  mundo")

    def test_english_aside_dropped_when_spanish_remains(self):
        text = "Access to the latest data for both accounts is limited and you can see the plan below.\n\nAcá va el plan para la semana, ¿te parece?"
        self.assertEqual(A.clean_owner_text(text, strip_narration=True), "Acá va el plan para la semana, ¿te parece?")


class Detectors(unittest.TestCase):
    def test_looks_broken(self):
        self.assertTrue(A.looks_broken('{"type": "function", "function": {"name": "grep"}}'))
        self.assertTrue(A.looks_broken("好的"))
        self.assertTrue(A.looks_broken("evalúa"))
        self.assertFalse(A.looks_broken("Acá va el borrador, ¿te parece?"))

    def test_language_detectors(self):
        self.assertTrue(A.is_english("I can propose a realistic weekly plan for the accounts and you can approve it"))
        self.assertTrue(A.is_spanish("Acá va el plan para la semana, ¿te parece bien?"))
        self.assertFalse(A.is_english("Acá va el plan para la semana"))


class Card(unittest.TestCase):
    ARGS = {"account": "studio", "format": "carousel", "hook": "Tienes ganas?", "caption": "Puedes probar la clase",
            "hashtags": "#barre", "scheduled_for": "2026-12-16T09:00:00-06:00", "why": "playbook idea"}

    def test_card_is_plain_spanish_with_approval_line(self):
        card = A.approval_card(self.ARGS)
        for bad in ("scheduled_for", "hook", "caption", "playbook", "T09:00"):
            self.assertNotIn(bad, card)
        self.assertIn("Formato: carrusel", card)
        self.assertIn("Cuándo: miércoles 16 de diciembre, 9:00 a. m.", card)
        self.assertIn("Podés probar", card)
        self.assertIn("no se publica nada hasta que lo aprobés", card)

    def test_description_callable_returns_the_card(self):
        self.assertEqual(A._approval_description({"args": self.ARGS}), A.approval_card(self.ARGS))


class Middleware(unittest.TestCase):
    def test_string_and_block_content_are_cleaned(self):
        for content in ("Tienes que ver", [{"type": "text", "text": "Tienes que ver"}]):
            r = A.OwnerFinishMiddleware._clean(ModelResponse(result=[AIMessage(content=content)]))
            got = r.result[0].content
            got = got if isinstance(got, str) else got[0]["text"]
            self.assertEqual(got, "Tenés que ver")

    def test_narration_before_a_tool_call_is_blanked(self):
        r = A.OwnerFinishMiddleware._clean(ModelResponse(result=[AIMessage(
            content=[{"type": "text", "text": "Voy a revisar los archivos. Dame un momento."}],
            tool_calls=[{"name": "read_file", "args": {}, "id": "1"}])]))
        self.assertEqual(r.result[0].content, [])

    def test_proposal_fields_are_cleaned_before_the_card_and_the_queue(self):
        msg = AIMessage(content="", tool_calls=[{"name": "propose_post", "id": "1", "args": dict(Card.ARGS)}])
        A.OwnerFinishMiddleware._clean(ModelResponse(result=[msg]))
        args = msg.tool_calls[0]["args"]
        self.assertEqual(args["hook"], "Tenés ganas?")
        self.assertEqual(args["caption"], "Podés probar la clase")
        self.assertNotIn("playbook", args["why"])

    def test_retry_when_answer_is_a_tool_schema_or_english_to_a_spanish_owner(self):
        mw = A.OwnerFinishMiddleware()
        request = SimpleNamespace(messages=[HumanMessage("Armame un plan para la semana, por favor, que no sé qué publicar")])
        broken = ModelResponse(result=[AIMessage(content='{"type": "function", "function": {"name": "grep"}}')])
        english = ModelResponse(result=[AIMessage(content="I can propose a realistic weekly plan for the accounts and you can approve it")])
        fine = ModelResponse(result=[AIMessage(content="Acá va el plan para la semana, ¿te parece?")])
        self.assertTrue(mw._needs_retry(broken, request))
        self.assertTrue(mw._needs_retry(english, request))
        self.assertFalse(mw._needs_retry(fine, request))

    def test_english_is_fine_when_the_owner_writes_english(self):
        mw = A.OwnerFinishMiddleware()
        request = SimpleNamespace(messages=[HumanMessage("Can you give me a plan for the week and the accounts?")])
        english = ModelResponse(result=[AIMessage(content="I can propose a realistic weekly plan for the accounts and you can approve it")])
        self.assertFalse(mw._needs_retry(english, request))


if __name__ == "__main__":
    unittest.main()
