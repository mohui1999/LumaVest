import unittest

from lumavest.tools.builtin import _SearchResultParser


class WebSearchToolTests(unittest.TestCase):
    def test_parser_extracts_title_url_and_snippet(self):
        parser = _SearchResultParser(5)
        parser.feed('''
            <a class="result__a" href="https://example.com">标题</a>
            <div class="result__snippet">摘要内容</div>
        ''')
        self.assertEqual(parser.results, [{
            "title": "标题", "url": "https://example.com", "snippet": "摘要内容",
        }])


if __name__ == "__main__":
    unittest.main()
