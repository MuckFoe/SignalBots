import unittest

from requirement_parse import Condition, FlightTime, Unreadable, describe, parse_condition


class NumberTests(unittest.TestCase):
    def test_fr2_at_least_bedrooms(self):
        self.assertEqual(parse_condition("bedrooms", "at least 5", "en"),
                         Condition(kind="number", subject="bedrooms", op=">=", number=5))

    def test_fr2_drive_time_under_hours(self):
        self.assertEqual(parse_condition("drive time", "under 6 h", "en"),
                         Condition(kind="number", subject="drive_time", op="<", number=360, unit="h"))

    def test_drive_time_minutes(self):
        self.assertEqual(parse_condition("Fahrzeit", "höchstens 90 Minuten", "de"),
                         Condition(kind="number", subject="drive_time", op="<=", number=90, unit="min"))

    def test_drive_time_decimal_comma(self):
        cond = parse_condition("Fahrzeit", "max 5,5 Std", "de")
        self.assertEqual((cond.op, cond.number, cond.unit), ("<=", 330, "h"))

    def test_straight_line_distance(self):
        self.assertEqual(parse_condition("straight-line distance", "≤ 3000 km", "en"),
                         Condition(kind="number", subject="crow_distance", op="<=", number=3000, unit="km"))

    def test_luftlinie_and_crow(self):
        self.assertEqual(parse_condition("Luftlinie", "unter 3.000 km", "de").subject, "crow_distance")
        self.assertEqual(parse_condition("distance as the crow flies", "max 3000 km", "en").subject,
                         "crow_distance")

    def test_price_per_night(self):
        self.assertEqual(parse_condition("price per night", "≤ 400 €", "en"),
                         Condition(kind="number", subject="price_per_night", op="<=", number=400, unit="€"))

    def test_total_price_german(self):
        self.assertEqual(parse_condition("Gesamtpreis", "unter 3000 Euro", "de"),
                         Condition(kind="number", subject="total_price", op="<", number=3000, unit="€"))

    def test_german_mindestens_and_symbols(self):
        self.assertEqual(parse_condition("Schlafzimmer", "mindestens 4", "de").op, ">=")
        self.assertEqual(parse_condition("beds", ">= 6", "en").subject, "beds")
        self.assertEqual(parse_condition("Bäder", "≥ 2", "de").subject, "bathrooms")
        self.assertEqual(parse_condition("bathrooms", "more than 1", "en").op, ">")

    def test_whole_phrase_in_name(self):
        # The model may hand over "at least 5 bedrooms" as the name.
        self.assertEqual(parse_condition("at least 5 bedrooms", None, "en"),
                         Condition(kind="number", subject="bedrooms", op=">=", number=5))


class YesNoTests(unittest.TestCase):
    def test_sauna_yes(self):
        self.assertEqual(parse_condition("sauna", "yes", "en"),
                         Condition(kind="yes_no", subject="amenity:sauna", wanted=True))

    def test_pets_allowed(self):
        self.assertEqual(parse_condition("pets allowed", None, "en"),
                         Condition(kind="yes_no", subject="rule:pets", wanted=True))

    def test_no_stairs(self):
        self.assertEqual(parse_condition("no stairs", None, "en"),
                         Condition(kind="yes_no", subject="amenity:stairs", wanted=False))

    def test_german_keine_haustiere(self):
        self.assertEqual(parse_condition("Haustiere", "nein", "de"),
                         Condition(kind="yes_no", subject="rule:pets", wanted=False))

    def test_fr16_sauna_without_condition(self):
        self.assertEqual(parse_condition("Sauna", None, "en"),
                         Condition(kind="yes_no", subject="amenity:sauna", wanted=True))

    def test_available(self):
        self.assertEqual(parse_condition("available", None, "en"),
                         Condition(kind="yes_no", subject="available", wanted=True))


class TextTests(unittest.TestCase):
    def test_fr2_lake_view(self):
        self.assertEqual(parse_condition("lake view", None, "en"),
                         Condition(kind="text", subject="text", text="lake view"))


class RejectTests(unittest.TestCase):
    def test_fr24_count_of_an_unlisted_thing_is_free_text(self):
        cond = parse_condition("Toiletten", "mindestens 2", "de")
        self.assertEqual((cond.kind, cond.text), ("text", "mindestens 2 Toiletten"))
        self.assertEqual(describe(cond, "Toiletten", "de"), "mindestens 2 Toiletten (Freitext)")
        self.assertIsInstance(parse_condition("Toiletten", "2", "de"), Unreadable)

    def test_fr5_bedrooms_nice(self):
        self.assertIsInstance(parse_condition("bedrooms", "nice", "en"), Unreadable)

    def test_number_subject_without_number(self):
        self.assertIsInstance(parse_condition("drive time", None, "en"), Unreadable)

    def test_fr18_flight_time(self):
        self.assertIsInstance(parse_condition("flight", "max 24 h", "en"), FlightTime)
        self.assertIsInstance(parse_condition("max 24 h flight", None, "en"), FlightTime)
        self.assertIsInstance(parse_condition("Flugzeit", "höchstens 4 Stunden", "de"), FlightTime)


class DescribeTests(unittest.TestCase):
    def test_fr2_echo(self):
        cond = parse_condition("bedrooms", "at least 5", "en")
        self.assertEqual(describe(cond, "bedrooms", "en"), "bedrooms: at least 5")
        self.assertEqual(describe(cond, "bedrooms", "de"), "bedrooms: mindestens 5")

    def test_drive_time_in_shown_unit(self):
        cond = parse_condition("drive time", "under 6 h", "en")
        self.assertEqual(describe(cond, "drive time", "en"), "drive time: under 6 h")

    def test_price(self):
        cond = parse_condition("price per night", "≤ 400 €", "en")
        self.assertEqual(describe(cond, "price per night", "de"), "price per night: höchstens 400 €")

    def test_yes_no(self):
        self.assertEqual(describe(parse_condition("Sauna", None, "en"), "Sauna", "en"), "Sauna: yes")
        self.assertEqual(describe(parse_condition("Sauna", None, "de"), "Sauna", "de"), "Sauna: ja")
        self.assertEqual(describe(parse_condition("no stairs", None, "en"), "no stairs", "en"), "stairs: no")

    def test_text(self):
        cond = parse_condition("lake view", None, "en")
        self.assertIn("lake view", describe(cond, "lake view", "en"))


if __name__ == "__main__":
    unittest.main()
