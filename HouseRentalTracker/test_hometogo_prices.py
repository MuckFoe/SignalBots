"""Casamundo's checkout answer: total, price per night and cleaning fee (spec 007 FR4)."""
from __future__ import annotations

import json
import os
import unittest

import scrapers

FIXTURE = os.path.join(os.path.dirname(__file__), "user_tests", "fixtures", "casamundo", "price-details.json")


class CasamundoPriceDetailsTest(unittest.TestCase):
    def setUp(self):
        with open(FIXTURE, encoding="utf-8") as fh:
            self.content = json.load(fh)["content"]

    def test_recorded_answer(self):
        # Recorded 2026-12-30: 14 nights for 8, €5,085.97 in all, two cleaning items (€29 + €265).
        night, total, cleaning, currency = scrapers._parse_price_details(self.content)
        self.assertAlmostEqual(night, 363.28, places=2)
        self.assertEqual(total, 5085.97)
        self.assertEqual(cleaning, 294.0)
        self.assertEqual(currency, "EUR")

    def test_no_cleaning_items(self):
        self.content["priceDetails"]["includedServices"] = []
        self.assertIsNone(scrapers._parse_price_details(self.content)[2])

    def test_older_shape_still_read(self):
        old = {"bookingDetails": {"currency": "EUR", "pricePerNight": 120, "totalPrice": "840,00", "cleaningFee": 60}}
        self.assertEqual(scrapers._parse_price_details(old), (120.0, 840.0, 60.0, "EUR"))
