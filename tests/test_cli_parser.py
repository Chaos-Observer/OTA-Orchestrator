import unittest

from ota.cli import build_parser


class CliGlobalOptionTests(unittest.TestCase):
    def parse(self, argv):
        return build_parser().parse_args(argv)

    def test_directory_options_work_before_subcommand(self):
        args = self.parse(["--home", "line-a", "--state-root", "state-a",
                           "--config-root", "config-a", "web"])
        self.assertEqual(args.command, "web")
        self.assertEqual(args.home, "line-a")
        self.assertEqual(args.state_root, "state-a")
        self.assertEqual(args.config_root, "config-a")

    def test_directory_options_work_after_subcommand(self):
        args = self.parse(["web", "--home", "line-b", "--state-root", "state-b",
                           "--config-root", "config-b"])
        self.assertEqual(args.command, "web")
        self.assertEqual(args.home, "line-b")
        self.assertEqual(args.state_root, "state-b")
        self.assertEqual(args.config_root, "config-b")

    def test_later_option_wins_when_both_positions_are_used(self):
        args = self.parse(["--state-root", "state-before", "web",
                           "--state-root", "state-after"])
        self.assertEqual(args.state_root, "state-after")

    def test_defaults_remain_stable(self):
        args = self.parse(["plan"])
        self.assertEqual(args.state_root, ".ota-state")
        self.assertEqual(args.config_root, "config")
        self.assertIsNone(args.home)


if __name__ == "__main__":
    unittest.main()
