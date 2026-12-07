import unittest

from temperature import c_to_f, f_to_c, parse, to_celsius


class TemperatureTest(unittest.TestCase):
    def test_c_to_f(self):
        self.assertEqual(c_to_f(100), 212)
        self.assertEqual(c_to_f(-40), -40)

    def test_f_to_c(self):
        self.assertEqual(f_to_c(212), 100)
        self.assertAlmostEqual(f_to_c(98.6), 37.0)

    def test_round_trip(self):
        for c in (-40, 0, 21.5, 100):
            self.assertAlmostEqual(f_to_c(c_to_f(c)), c)

    def test_parse(self):
        self.assertEqual(parse("21.5C"), (21.5, "C"))
        self.assertEqual(parse(" 70F "), (70.0, "F"))

    def test_parse_lowercase(self):
        self.assertEqual(parse("70f"), (70.0, "F"))

    def test_parse_rejects_unknown_unit(self):
        with self.assertRaises(ValueError):
            parse("300K")

    def test_to_celsius(self):
        self.assertAlmostEqual(to_celsius("50F"), 10.0)
        self.assertEqual(to_celsius("10C"), 10.0)


if __name__ == "__main__":
    unittest.main()
