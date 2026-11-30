import html
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch


os.environ.setdefault("GEMINI_API_KEY", "test-key")

import bot_giornali


def _visibile(testo):
    return html.unescape(testo)


class GeminiTests(unittest.TestCase):
    def setUp(self):
        bot_giornali._modello_buono = None
        self.addCleanup(setattr, bot_giornali, "_modello_buono", None)

    def test_dopo_una_risposta_parte_dal_modello_che_ha_risposto(self):
        models = Mock()
        models.generate_content.side_effect = [RuntimeError("503 UNAVAILABLE"), self._response(),
                                               self._response()]
        with (
            patch.object(bot_giornali, "client", SimpleNamespace(models=models)),
            patch.object(bot_giornali, "modelli_disponibili", lambda: ["primo-flash", "secondo-flash"]),
            patch.object(bot_giornali.time, "sleep"),
        ):
            bot_giornali._genera_json(object(), "prompt", prima_flash=True, solo_flash=True)
            bot_giornali._genera_json(object(), "prompt", prima_flash=True, solo_flash=True)
        self.assertEqual([c.kwargs["model"] for c in models.generate_content.call_args_list],
                         ["primo-flash", "secondo-flash", "secondo-flash"])

    def _response(self):
        return SimpleNamespace(
            parsed={"notizie": [{"testo": "Notizia"}]},
            candidates=[],
        )

    def test_errore_500_o_504_passa_al_modello_successivo(self):
        for errore in ("500 INTERNAL. An internal error has occurred.",
                       "504 DEADLINE_EXCEEDED. The request timed out."):
            bot_giornali._modello_buono = None
            models = Mock()
            models.generate_content.side_effect = [RuntimeError(errore), self._response()]
            with (
                patch.object(bot_giornali, "client", SimpleNamespace(models=models)),
                patch.object(bot_giornali, "modelli_disponibili", lambda: ["primo-flash", "secondo-flash"]),
                patch.object(bot_giornali.time, "sleep") as sleep,
            ):
                risultato = bot_giornali._genera_json(object(), "prompt", prima_flash=True, solo_flash=True)
            self.assertEqual(risultato, [{"testo": "Notizia"}])
            self.assertEqual([c.kwargs["model"] for c in models.generate_content.call_args_list],
                             ["primo-flash", "secondo-flash"])
            sleep.assert_not_called()

    def test_quota_giornaliera_passa_subito_al_modello_successivo(self):
        models = Mock()
        models.generate_content.side_effect = [
            RuntimeError(
                "429 RESOURCE_EXHAUSTED "
                "GenerateRequestsPerDayPerProjectPerModel-FreeTier"
            ),
            self._response(),
        ]
        client = SimpleNamespace(models=models)

        with (
            patch.object(bot_giornali, "client", client),
            patch.object(bot_giornali, "modelli_disponibili", lambda: ["primo", "secondo"]),
            patch.object(bot_giornali.time, "sleep") as sleep,
        ):
            risultato = bot_giornali._genera_json(object(), "prompt")

        self.assertEqual(risultato, [{"testo": "Notizia"}])
        self.assertEqual(models.generate_content.call_count, 2)
        self.assertEqual(
            [call.kwargs["model"] for call in models.generate_content.call_args_list],
            ["primo", "secondo"],
        )
        sleep.assert_not_called()

    def test_sceglie_da_solo_i_flash_stabili_piu_recenti(self):
        nomi = ["models/gemini-3.8-flash", "models/gemini-3.6-flash", "models/gemini-3-flash-preview",
                "models/gemini-3.5-flash-lite", "models/gemini-3.1-flash-lite", "models/gemini-2.5-flash-lite",
                "models/gemini-3.8-flash-tts", "models/gemini-3.1-pro-preview", "models/gemini-10.0-flash"]
        self.assertEqual(bot_giornali._scegli_modelli(nomi), [
            "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-10.0-flash", "gemini-3.8-flash",
            "gemini-3.6-flash"])

    def test_senza_elenco_usa_i_modelli_di_riserva(self):
        client = SimpleNamespace(models=SimpleNamespace(list=Mock(side_effect=RuntimeError("rete"))))
        with patch.object(bot_giornali, "client", client), patch.object(bot_giornali, "_modelli_scelti", None):
            self.assertEqual(bot_giornali.modelli_disponibili(), bot_giornali.MODELLI)

    def test_elenco_da_google_viene_usato(self):
        modelli = [SimpleNamespace(name="models/gemini-4.0-flash-lite", supported_actions=["generateContent"]),
                   SimpleNamespace(name="models/gemini-4.0-flash", supported_actions=["generateContent"]),
                   SimpleNamespace(name="models/gemini-4.0-flash-image", supported_actions=["generateContent"])]
        client = SimpleNamespace(models=SimpleNamespace(list=Mock(return_value=modelli)))
        with patch.object(bot_giornali, "client", client), patch.object(bot_giornali, "_modelli_scelti", None):
            self.assertEqual(bot_giornali.modelli_disponibili(), ["gemini-4.0-flash-lite", "gemini-4.0-flash"])

    def test_modello_che_non_risponde_passa_al_successivo(self):
        import httpx
        models = Mock()
        models.generate_content.side_effect = [httpx.ReadTimeout("timed out"), self._response()]
        with (
            patch.object(bot_giornali, "client", SimpleNamespace(models=models)),
            patch.object(bot_giornali, "modelli_disponibili", lambda: ["g-3.8-flash", "g-3.6-flash"]),
            patch.object(bot_giornali.time, "sleep") as sleep,
        ):
            risultato = bot_giornali._genera_json(object(), "prompt", prima_flash=True, solo_flash=True)
        self.assertEqual(risultato, [{"testo": "Notizia"}])
        self.assertEqual([c.kwargs["model"] for c in models.generate_content.call_args_list],
                         ["g-3.8-flash", "g-3.6-flash"])
        self.assertEqual(models.generate_content.call_args_list[0].kwargs["config"]["http_options"],
                         {"timeout": bot_giornali.TIMEOUT_GEMINI * 1000})
        sleep.assert_not_called()

    def test_modello_inesistente_passa_al_successivo(self):
        models = Mock()
        models.generate_content.side_effect = [
            RuntimeError("404 NOT_FOUND. models/vecchio is not found for API version v1beta"),
            self._response(),
        ]
        client = SimpleNamespace(models=models)

        with (
            patch.object(bot_giornali, "client", client),
            patch.object(bot_giornali, "modelli_disponibili", lambda: ["vecchio", "nuovo"]),
            patch.object(bot_giornali.time, "sleep") as sleep,
        ):
            risultato = bot_giornali._genera_json(object(), "prompt")

        self.assertEqual(risultato, [{"testo": "Notizia"}])
        sleep.assert_not_called()

    def test_quota_temporanea_rispetta_retry_delay(self):
        models = Mock()
        models.generate_content.side_effect = [
            RuntimeError(
                "429 RESOURCE_EXHAUSTED. Please retry in 2.4s."
            ),
            self._response(),
        ]
        client = SimpleNamespace(models=models)

        with (
            patch.object(bot_giornali, "client", client),
            patch.object(bot_giornali, "modelli_disponibili", lambda: ["unico"]),
            patch.object(bot_giornali.time, "sleep") as sleep,
        ):
            risultato = bot_giornali._genera_json(object(), "prompt")

        self.assertEqual(risultato, [{"testo": "Notizia"}])
        sleep.assert_called_once_with(4)

    def test_503_riprova_tutti_i_modelli_dopo_backoff(self):
        models = Mock()
        models.generate_content.side_effect = [
            RuntimeError("503 UNAVAILABLE: high demand"),
            RuntimeError("503 UNAVAILABLE: high demand"),
            self._response(),
        ]
        client = SimpleNamespace(models=models)

        with (
            patch.object(bot_giornali, "client", client),
            patch.object(bot_giornali, "modelli_disponibili", lambda: ["primo", "secondo"]),
            patch.object(bot_giornali, "MAX_CICLI_GEMINI", 3),
            patch.object(bot_giornali, "ATTESA_503_GEMINI", 5),
            patch.object(bot_giornali.time, "sleep") as sleep,
        ):
            risultato = bot_giornali._genera_json(object(), "prompt")

        self.assertEqual(risultato, [{"testo": "Notizia"}])
        self.assertEqual(
            [call.kwargs["model"] for call in models.generate_content.call_args_list],
            ["primo", "secondo", "primo"],
        )
        sleep.assert_called_once_with(5)


class DivisioneMessaggiTests(unittest.TestCase):
    def test_sanitizza_rimuove_anche_tag_html_malformati(self):
        testo = (
            "Per la porta, <b >Guglielmo Vicario è in pole. "
            "Valutati anche <b>Lucas Chevalier</b> e **Noah Atubolu**."
        )

        risultato = bot_giornali._sanitizza_markup(testo)

        self.assertEqual(
            html.unescape(risultato),
            "Per la porta, Guglielmo Vicario è in pole. "
            "Valutati anche Lucas Chevalier e Noah Atubolu.",
        )
        self.assertNotIn("<", risultato)
        self.assertNotIn("*", risultato)

    def test_divide_senza_perdere_testo(self):
        testo = (
            "Mario &amp; Luigi discutono con la Juventus. "
            "La trattativa prosegue senza interruzioni e con nuovi incontri. "
            "La decisione finale arriverà domani."
        )

        parti = bot_giornali._dividi_testo(testo, limite=55)

        self.assertGreater(len(parti), 1)
        self.assertTrue(
            all(bot_giornali._lunghezza_visibile(parte) <= 55 for parte in parti)
        )
        self.assertEqual(
            " ".join(_visibile(parte) for parte in parti),
            _visibile(testo),
        )


class InvioTelegramTests(unittest.TestCase):
    def test_parti_successive_rispondono_al_messaggio_precedente(self):
        risposte = []
        for message_id in (101, 102, 103):
            risposta = Mock(ok=True)
            risposta.json.return_value = {
                "ok": True,
                "result": {"message_id": message_id},
            }
            risposte.append(risposta)

        notizie = [{"testo": "testo", "fonte": "TUTTO"}]
        with (
            patch.object(
                bot_giornali,
                "_dividi_testo",
                return_value=["prima", "seconda", "terza"],
            ),
            patch.object(
                bot_giornali.requests,
                "post",
                side_effect=risposte,
            ) as post,
            patch.object(bot_giornali.time, "sleep"),
        ):
            risultato = bot_giornali.send_to_telegram(notizie)

        self.assertTrue(risultato)
        payload = [call.kwargs["json"] for call in post.call_args_list]
        # Rich Message: fonte nel titolo e "Parte 1 di 3" in fondo.
        html = payload[0]["rich_message"]["html"]
        self.assertIn("Tuttosport</h2>", html)
        self.assertIn("<footer>Parte 1 di 3</footer>", html)
        self.assertNotIn("reply_parameters", payload[0])
        self.assertEqual(
            payload[1]["reply_parameters"],
            {"message_id": 101, "allow_sending_without_reply": True},
        )
        self.assertEqual(
            payload[2]["reply_parameters"],
            {"message_id": 102, "allow_sending_without_reply": True},
        )


class GestioneDropboxTests(unittest.TestCase):
    def _documento_temporaneo(self):
        handle = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
        handle.write(b"PDF")
        handle.close()
        return {
            "local_path": handle.name,
            "dropbox_path": "/notiziejr/test.pdf",
            "original_name": "test.pdf",
        }

    def test_errore_gemini_conserva_pdf_remoto(self):
        documento = self._documento_temporaneo()

        with (
            patch.object(
                bot_giornali,
                "generate_news_from_pdf",
                side_effect=RuntimeError("429 RESOURCE_EXHAUSTED"),
            ),
            patch.object(bot_giornali, "delete_files_from_dropbox") as delete,
        ):
            risultato = bot_giornali.elabora_documento(documento)

        self.assertFalse(risultato)
        delete.assert_not_called()
        self.assertFalse(os.path.exists(documento["local_path"]))

    def test_lettura_riuscita_cancella_pdf_remoto(self):
        documento = self._documento_temporaneo()

        with (
            patch.object(bot_giornali, "generate_news_from_pdf", return_value=[]),
            patch.object(bot_giornali, "delete_files_from_dropbox") as delete,
        ):
            risultato = bot_giornali.elabora_documento(documento)

        self.assertTrue(risultato)
        delete.assert_called_once_with([documento["dropbox_path"]])
        self.assertFalse(os.path.exists(documento["local_path"]))


if __name__ == "__main__":
    unittest.main()
