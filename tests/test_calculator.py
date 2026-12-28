"""The `calculate` job answers exactly, refuses what it cannot do, and never evaluates
what it was handed."""
import sys
import unittest

from helpers.core import edition

try:
    import pint  # noqa: F401
    _HAVE_PINT = True
except ImportError:
    _HAVE_PINT = False


class TestSums(unittest.TestCase):
    def test_sums_are_exact_with_percentages_and_functions(self) -> None:
        from helpers.info.calculator import evaluate

        self.assertEqual(evaluate("(12.5 * 3) + 8"), 45.5)
        self.assertEqual(evaluate("2 ** 100"), 1267650600228229401496703205376)
        self.assertEqual(evaluate("7 // 2"), 3)
        self.assertEqual(evaluate("2^10"), 1024)
        self.assertEqual(evaluate("17 % 5"), 2)

        self.assertEqual(evaluate("15% of 240"), 36)
        self.assertEqual(evaluate("sqrt(144) + 3 × 2"), 18)
        self.assertAlmostEqual(evaluate("2 * pi"), 6.283185307179586)

    def test_what_is_not_a_sum_or_is_too_big_is_refused_not_run(self) -> None:
        # Whatever a page or an email puts in a sum must never reach eval.
        from helpers.info.calculator import evaluate

        for hostile in ("__import__('os').system('calc')", "open('x').read()", "().__class__", "[1][0]", "1 if 1 else 2", "lambda: 1"):
            with self.subTest(expression=hostile):
                with self.assertRaises(ValueError):
                    evaluate(hostile)

        with self.assertRaises(ValueError):
            evaluate("9 ** 9 ** 9")
        with self.assertRaises(ValueError):
            evaluate("10 ** 100000")


@unittest.skipUnless(_HAVE_PINT, "pint is not installed")
class TestConversions(unittest.TestCase):
    def test_units_convert_and_what_cannot_be_says_so(self) -> None:
        from helpers.info.calculator import answer

        self.assertEqual(answer("5 miles to km"), "5 miles = 8.04672 km")
        self.assertEqual(answer("2 litres in ml"), "2 litres = 2000 ml")

        with self.assertRaisesRegex(ValueError, "can't convert"):
            answer("5 kg to km")
        with self.assertRaisesRegex(ValueError, "don't know the unit"):
            answer("5 florps to km")

        # No rates are fetched: money is not a unit, so it is said not to be one.

        with self.assertRaisesRegex(ValueError, "don't know the unit"):
            answer("100 EUR to PLN")


class TestTheJob(unittest.TestCase):
    def test_it_answers_in_a_sentence_and_says_what_went_wrong(self) -> None:
        from modules.basics import calculate

        self.assertEqual(calculate("15% of 240"), "15% of 240 = 36")
        self.assertIn("divides by zero", calculate("1 / 0"))
        self.assertIn("What should I work out", calculate("  "))

    def test_without_pint_sums_still_work_and_units_say_what_to_do(self) -> None:
        from unittest import mock

        from helpers.info import calculator
        from modules.basics import calculate

        with mock.patch.dict(sys.modules, {"pint": None}):
            self.assertEqual(calculate("2 + 2"), "2 + 2 = 4")
            self.assertIn(edition.pick("run install.bat again", "./wony.sh setup"), calculate("5 miles to km"))
        calculator._registry.cache_clear()
