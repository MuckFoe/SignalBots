import unittest

import listing_calc


class ComputeTest(unittest.TestCase):
    def test_price_per_person_per_night(self):
        r = listing_calc.compute("price_per_person_per_night",
                                 {"price_total": 1200, "price_nights": 4, "max_guests": 6})
        self.assertEqual(r, 50)

    def test_price_per_night(self):
        self.assertEqual(listing_calc.compute(
            "price_per_night", {"price_total": 1200, "price_nights": 4}), 300)

    def test_price_per_person(self):
        self.assertEqual(listing_calc.compute(
            "price_per_person", {"price_total": 1200, "max_guests": 6}), 200)

    def test_beds_per_guest(self):
        self.assertEqual(listing_calc.compute(
            "beds_per_guest", {"beds": 3, "max_guests": 6}), 0.5)

    def test_unknown_operation(self):
        with self.assertRaises(ValueError):
            listing_calc.compute("nope", {})

    def test_missing_input(self):
        with self.assertRaises(ValueError):
            listing_calc.compute("price_per_night", {"price_total": 1200})

    def test_non_numeric_input(self):
        with self.assertRaises(ValueError):
            listing_calc.compute("price_per_night",
                                 {"price_total": "abc", "price_nights": 4})

    def test_bool_and_nan_rejected(self):
        with self.assertRaises(ValueError):
            listing_calc.compute("price_per_night",
                                 {"price_total": True, "price_nights": 4})
        with self.assertRaises(ValueError):
            listing_calc.compute("price_per_night",
                                 {"price_total": float("nan"), "price_nights": 4})

    def test_zero_divisor(self):
        with self.assertRaises(ValueError):
            listing_calc.compute("price_per_night",
                                 {"price_total": 1200, "price_nights": 0})

    def test_required_keys_exposed(self):
        self.assertEqual(set(listing_calc.OPERATIONS["price_per_person_per_night"].keys),
                         {"price_total", "price_nights", "max_guests"})
        for name, op in listing_calc.OPERATIONS.items():
            self.assertEqual(listing_calc.required_keys(name), op.keys)
        with self.assertRaises(ValueError):
            listing_calc.required_keys("nope")


if __name__ == "__main__":
    unittest.main()
