"""Only report measured usage and fixed counter names."""

import unittest

from opencode_ci import session_counts


class SessionCounts(unittest.TestCase):
    def test_export_counts_exclude_content_and_unknown_usage(self):
        usage = {"input": 20, "output": 4, "reasoning": 2, "cache": {"read": 30, "write": 1}}
        result = session_counts([
            {"type": "user", "text": "ignored"},
            {"type": "assistant", "tokens": usage, "content": [{"type": "tool", "name": "ignored"}]},
            {"type": "compaction", "tokens": usage},
            {"type": "assistant", "tokens": {"input": 12}},
        ])
        self.assertEqual(result, dict(turns=2, compactions=1, tools=1, missing_usage=1,
                                      input=40, output=8, reasoning=4, cache_read=60, cache_write=2))
