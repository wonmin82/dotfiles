import io
import unittest

from run_suite import run


class RunnerPolicy(unittest.TestCase):
    def test_allowed_and_unexpected_skip_and_missing_case(self):
        class Fixture(unittest.TestCase):
            def test_pass(self):
                pass

            @unittest.skip('fixture skip')
            def test_skip(self):
                pass

        def suite():
            return unittest.defaultTestLoader.loadTestsFromTestCase(Fixture)

        required = Fixture('test_pass').id()
        optional = Fixture('test_skip').id()
        self.assertEqual(run(suite(), stream=io.StringIO()), 0)
        self.assertEqual(run(suite(), expected={required}, allowed_skips={optional}, stream=io.StringIO()), 0)
        output = io.StringIO()
        self.assertEqual(run(suite(), expected={required, optional, 'missing'}, stream=output), 1)
        self.assertIn('Missing required test: missing', output.getvalue())
        self.assertIn(f'{optional} (skipped)', output.getvalue())
        self.assertIn('Mandatory CI coverage: FAILED', output.getvalue())

    def test_subtests_count_per_case_and_empty_suite_fails(self):
        class Fixture(unittest.TestCase):
            def test_pass(self):
                pass

            def test_failed(self):
                for value in (1, 2):
                    with self.subTest(value=value):
                        self.assertEqual(value, 3)

            def test_error(self):
                raise RuntimeError('fixture error')

        suite = unittest.defaultTestLoader.loadTestsFromTestCase(Fixture)
        output = io.StringIO()
        self.assertEqual(run(suite, stream=output), 1)
        self.assertIn('Ran: 3 | Passed: 1 | Failed: 1 | Errors: 1 | Skipped: 0', output.getvalue())
        self.assertEqual(run(unittest.TestSuite(), expected={'missing'}, stream=io.StringIO()), 1)

    def test_never_credit_a_suite_with_only_nonapplicable_cases(self):
        class Fixture(unittest.TestCase):
            def test_pass(self):
                pass

        case = Fixture('test_pass')
        self.assertEqual(run(unittest.TestSuite([case]), expected=set(), allowed_skips={case.id()},
                             stream=io.StringIO()), 1)
