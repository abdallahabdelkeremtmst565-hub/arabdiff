#!/usr/bin/env python3
"""CI workflow must pin every action to a full commit SHA, never a tag."""
import os
import re
import unittest

def rd(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


HERE = os.path.dirname(os.path.abspath(__file__))
WF = os.path.join(HERE, "..", ".github", "workflows")


class TestCiPins(unittest.TestCase):
    def test_actions_pinned_to_sha(self):
        files = [f for f in os.listdir(WF) if f.endswith((".yml", ".yaml"))]
        self.assertTrue(files, "no workflow files found")
        for f in files:
            text = rd(os.path.join(WF, f))
            for m in re.finditer(r"uses:\s*([^\s#]+)", text):
                action = m.group(1)
                ref = action.rsplit("@", 1)[-1] if "@" in action else ""
                self.assertRegex(ref, r"^[0-9a-f]{40}$",
                                 f"{f}: action {action} is not pinned to a full commit SHA")


if __name__ == "__main__":
    unittest.main()
