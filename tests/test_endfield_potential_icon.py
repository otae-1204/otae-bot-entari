import unittest


from plugins.endfield.rendering import operator


class EndfieldPotentialIconTests(unittest.TestCase):

    def test_out_of_range_levels_use_the_nearest_state(self) -> None:
        self.assertEqual(operator.potential_star_src(-1), operator.potential_star_src(0))
        self.assertEqual(operator.potential_star_src(9), operator.potential_star_src(5))


if __name__ == "__main__":
    unittest.main()
