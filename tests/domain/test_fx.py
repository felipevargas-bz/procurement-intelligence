from asyncio import run
from datetime import datetime, timezone
import unittest

import httpx

from app.domain.fx import convert, rate_decimal
from app.domain.rules import Money
from app.processing.ecb import URL, fetch, parse_rates
from app.processing.trm import parse_trm
from app.processing.worker import StageFailure


def xml(day, rate="1.0880"):
    return (f"<?xml version='1.0' encoding='UTF-8'?>"
            f"<Envelope xmlns='http://www.ecb.int/vocabulary/2002-08-01/eurofxref'>"
            f"<Cube><Cube time='{day}'><Cube currency='USD' rate='{rate}'/></Cube></Cube></Envelope>").encode()


class FX(unittest.TestCase):
    def test_crossed_conversion_freezes_both_rate_ids_and_rounds_once(self):
        rates = [
            {"id": "exercise-eur", "base_currency": "EUR", "quote_currency": "USD", "rate": "1.10"},
            {"id": "exercise-cop", "base_currency": "USD", "quote_currency": "COP", "rate": "4000"},
        ]
        result = convert(Money(amount="170000", currency="EUR"), "COP", rates)
        self.assertEqual((result.amount, result.direction, result.rate_ids),
                         ("748000000.00", "CROSS", ("exercise-eur", "exercise-cop")))
        self.assertEqual(convert(Money(amount="748000000", currency="COP"), "EUR", rates).amount, "170000.00")
        self.assertEqual(convert(Money(amount="0.01", currency="EUR"), "COP",
                                 [rates[0] | {"rate": "1.25"}, rates[1]]).amount, "50.00")

    def test_colombian_feed_rejects_a_future_quote(self):
        now = datetime(2026, 12, 10, 23, tzinfo=timezone.utc)
        publication = b'[{"valor":"3530.93","unidad":"COP","vigenciadesde":"2026-12-11","vigenciahasta":"2026-12-11"},{"valor":"3486.37","unidad":"COP","vigenciadesde":"2026-12-10","vigenciahasta":"2026-12-10"}]'
        self.assertEqual(parse_trm(publication, now)["rate"], "3486.37")

    def test_reference_exactness_and_inverse(self):
        rate = {"base_currency": "EUR", "quote_currency": "USD", "rate": "1.10"}
        result = convert(Money(amount="170000", currency="EUR"), "USD", rate)
        self.assertEqual((result.amount, result.direction, result.unrounded), ("187000.00", "DIRECT", "187000.00"))
        self.assertEqual(convert(Money(amount="187000", currency="USD"), "EUR", rate).amount, "170000.00")
        self.assertEqual(convert(Money(amount="1.00", currency="EUR"), "USD", rate | {"rate": "1.005"}).amount, "1.01")
        self.assertIsNone(convert(Money(amount="100", currency="COP"), "USD", rate))

    def test_unsupported_rate_and_overflow(self):
        for value in ("0", "-1", "NaN", "1e-4", "1.123456789", "123456789012345678.1"):
            with self.assertRaises(ValueError):
                rate_decimal(value)
        with self.assertRaises(ValueError):
            convert(Money(amount="999999999999999999", currency="EUR"), "USD",
                    {"base_currency": "EUR", "quote_currency": "USD", "rate": "2"})

    def test_workday_date_retention_and_stale_feed(self):
        weekend = datetime(2026, 12, 13, 12, tzinfo=timezone.utc)
        item = parse_rates(xml("2026-12-11"), weekend)
        self.assertEqual((item["effective"].isoformat(), item["rate"], item["url"]),
                         ("2026-12-11", "1.0880", URL))
        for day in ("2026-12-01", "2026-12-14"):
            with self.assertRaises(StageFailure) as raised:
                parse_rates(xml(day), weekend)
            self.assertEqual(raised.exception.code, "FX_STALE")
        with self.assertRaises(StageFailure):
            parse_rates(b'<!DOCTYPE e [<!ENTITY text SYSTEM "file:///etc/passwd">]><e/>', weekend)

    def test_mock_official_feed_and_no_fallback(self):
        publication = datetime.now(timezone.utc).date().isoformat()

        class Raw(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield xml(publication)

        def official(request):
            self.assertEqual(str(request.url), URL)
            return httpx.Response(200, stream=Raw())

        self.assertEqual(run(fetch(httpx.MockTransport(official)))["rate"], "1.0880")
        with self.assertRaises(StageFailure) as raised:
            run(fetch(httpx.MockTransport(lambda _: httpx.Response(503))))
        self.assertEqual(raised.exception.code, "FX_UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
