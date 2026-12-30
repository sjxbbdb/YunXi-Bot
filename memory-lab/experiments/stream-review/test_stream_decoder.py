import json
import random
import unittest

from stream_decoder import ReplyDecoder


class ReplyDecoderTests(unittest.TestCase):
    def test_publishes_first_reply_character_before_object_is_complete(self):
        decoder = ReplyDecoder(allow_evidence=True)
        self.assertEqual(decoder.feed(' {"use":true,"reply":"'), "")
        self.assertEqual(decoder.feed("云"), "云")
        self.assertEqual(decoder.feed("熙"), "云熙")
        self.assertEqual(decoder.feed('"}\n'), "云熙")
        self.assertEqual(
            decoder.finish(' {"use":true,"reply":"云熙"}\n'),
            {"use": True, "reply": "云熙"},
        )

    def test_reply_first_waits_for_delimited_use(self):
        decoder = ReplyDecoder(allow_evidence=False)
        self.assertEqual(decoder.feed('{"reply":"答案","use":fals'), "")
        self.assertEqual(decoder.feed("e "), "")
        self.assertEqual(decoder.feed("}"), "答案")
        self.assertEqual(
            decoder.finish('{"reply":"答案","use":false }'),
            {"use": False, "reply": "答案"},
        )

    def test_cannot_publish_with_unauthorized_or_forged_use(self):
        for prefix, invalid in (
            ('{"reply":"答案","use":', "true}"),
            ('{"reply":"答案","use":false', "e}"),
            ('{"reply":"答案","use":false ', ',"use":true}'),
            ('{"role', '":' + json.dumps('"reply":"答案') + "}"),
            ('{"use":false,"rep', 'lied":"答案"}'),
            ('{"use":false,"reply":', '{"reply":"答案"}}'),
            ('{"use":false,"use', '":false,"reply":"答案"}'),
        ):
            with self.subTest(prefix=prefix, invalid=invalid):
                decoder = ReplyDecoder(allow_evidence=False)
                self.assertEqual(decoder.feed(prefix), "")
                with self.assertRaises(ValueError):
                    decoder.feed(invalid)
                with self.assertRaises(ValueError):
                    decoder.finish(prefix + invalid)

    def test_escaped_scalar_is_atomic_across_fragments(self):
        decoder = ReplyDecoder(allow_evidence=True)
        pieces = ['{"use":false,"reply":"中', r"\uD83D", r"\uD", 'E00', '"}']
        expected = ["中", "中", "中", "中😀", "中😀"]
        self.assertEqual([decoder.feed(piece) for piece in pieces], expected)
        self.assertEqual(decoder.finish("".join(pieces))["reply"], "中😀")

    def test_both_key_orders_and_all_two_way_splits(self):
        reply = '云熙😀"\\/\n\t\b\f\r𝄞'
        for raw in (
            json.dumps({"use": False, "reply": reply}, ensure_ascii=False),
            json.dumps({"reply": reply, "use": True}, ensure_ascii=True),
            r'{"\u0075se":false,"re\u0070ly":"\u4E91\u7199\uD83D\uDE00\"\\\/\n\t\b\f\r\uD834\uDD1E"}',
        ):
            for split in range(len(raw) + 1):
                with self.subTest(raw=raw, split=split):
                    decoder = ReplyDecoder(allow_evidence=True)
                    prefix = decoder.feed(raw[:split])
                    self.assertTrue(reply.startswith(prefix))
                    self.assertEqual(decoder.feed(raw[split:]), reply)
                    self.assertEqual(decoder.finish(raw), json.loads(raw))

    def test_single_character_and_seeded_random_fragments(self):
        raw = json.dumps({"use": True, "reply": "云😀熙" * 100})
        randomizer = random.Random(42)
        for width in (1, 13, 41):
            decoder = ReplyDecoder(allow_evidence=True)
            previous = ""
            index = 0
            while index < len(raw):
                end = index + randomizer.randint(1, width)
                prefix = decoder.feed(raw[index:end])
                self.assertTrue(prefix.startswith(previous))
                previous = prefix
                index = end
            self.assertEqual(previous, "云😀熙" * 100)
            self.assertEqual(decoder.finish(raw), json.loads(raw))

    def test_rejects_schema_or_syntax_errors(self):
        invalid = [
            '{}', '[]', '{"use":false}', '{"reply":"x"}',
            '{"use":false,"reply":""}', '{"use":0,"reply":"x"}',
            '{"use":"false","reply":"x"}', '{"use":null,"reply":"x"}',
            '{"use":false,"reply":42}', '{"use":false,"reply":true}',
            '{"use":false,"reply":"x","extra":true}',
            '{"reply":"x","reply":"y","use":false}',
            r'{"use":false,"\u0075se":false,"reply":"x"}',
            '{"use":false,"reply":"x",}', '{"use":false,"reply":"x"} {}',
            '{"use":false,"reply":"x"}\u00a0', '\ufeff{"use":false,"reply":"x"}',
            '{"use":false "reply":"x"}', '{"use":false,"reply":"x}',
            '{"use":false,"reply":"x\ny"}', '{"use":false,"reply":"' + "字" * 301 + '"}',
            r'{"use":false,"reply":"\uDE00"}',
            r'{"use":false,"reply":"\uD83D\u0041"}',
            r'{"use":false,"reply":"\uD83D"}',
            r'{"use":false,"reply":"\uD83D\t"}',
            r'{"use":false,"reply":"\u１２３４"}',
            r'{"use":false,"reply":"\x20"}',
        ]
        for raw in invalid:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                decoder = ReplyDecoder(allow_evidence=True)
                for char in raw:
                    decoder.feed(char)
                decoder.finish(raw)

    def test_final_requires_exact_stream_and_complete_object(self):
        raw = '{"use":false,"reply":"x"}'
        for streamed, final in (
            (raw[:-1], raw),
            (raw[:-1], raw[:-1]),
            (raw, raw + "\n"),
            (raw, '{"reply":"x","use":false}'),
            ("", raw),
        ):
            with self.subTest(streamed=streamed, final=final):
                decoder = ReplyDecoder(allow_evidence=False)
                decoder.feed(streamed)
                with self.assertRaises(ValueError):
                    decoder.finish(final)


if __name__ == "__main__":
    unittest.main()
