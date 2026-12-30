import itertools
import unittest

from elsewhere.culprits import OutOfPatience, find_causes


def nobody(_):
    return []


class FindCausesTest(unittest.TestCase):
    def test_finds_a_single_cause_among_many(self):
        for guilty in range(20):
            causes, finished = find_causes(range(20), lambda items: guilty in items, nobody)
            self.assertEqual((causes, finished), ([[guilty]], True))

    def test_finds_things_that_only_matter_together(self):
        for pair in itertools.combinations(range(9), 2):
            causes, _ = find_causes(range(9), lambda items: set(pair) <= set(items), nobody)
            self.assertEqual(causes, [list(pair)])

    def test_finds_every_independent_cause(self):
        causes, _ = find_causes(range(12), lambda items: 3 in items or 8 in items, nobody)
        self.assertEqual(sorted(causes), [[3], [8]])

    def test_tries_suspects_first(self):
        tried = []

        def fails(items):
            tried.append(list(items))
            return 777 in items

        causes, _ = find_causes(range(1000), fails, lambda items: [777] if 777 in items else [])
        self.assertEqual(causes, [[777]])
        self.assertEqual(tried[0], [777])
        self.assertEqual(len(tried), 2, "one run to find it, one to see that it was the only one")

    def test_needs_few_runs(self):
        runs = []

        def fails(items):
            runs.append(items)
            return 700 in items

        find_causes(range(1000), fails, nobody)
        self.assertLess(len(runs), 30)

    def test_settles_for_less_when_out_of_patience(self):
        runs = itertools.count(1)

        def fails(items):
            if next(runs) > 4:
                raise OutOfPatience
            return 0 in items

        causes, finished = find_causes(range(100), fails, nobody)
        self.assertFalse(finished)
        self.assertIn(0, causes[0])
        self.assertLess(len(causes[0]), 100)
