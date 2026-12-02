import unittest
from collector import parse_comments, metadata, article_url, discover, dt
class Tests(unittest.TestCase):
    def test_habr(self):
        h='<div class="tm-comment"><time datetime="2026-08-12T08:06:03Z"></time><div class="tm-comment__body-content">Первый комментарий!</div></div>'
        self.assertEqual(parse_comments(h,'habr'), [('Первый комментарий!',dt('2026-08-12T08:06:03Z'))])
    def test_pikabu(self):
        h='<div class="comment"><time datetime="2026-08-12T08:06:03Z"></time><div class="comment__content"><div class="comment__body">Текст</div></div></div>'
        self.assertEqual(len(parse_comments(h,'pikabu')),1)
    def test_vc(self):
        self.assertEqual(parse_comments('<div class="comment"><div class="comment__text">Текст</div></div>','vc'),[('Текст',None)])
    def test_meta(self):
        self.assertEqual(metadata('<h1>Статья</h1><meta property="article:published_time" content="2026-08-12T00:00:00Z">','x')['article_date'],dt('2026-08-12T00:00:00Z'))
    def test_discover(self):
        self.assertEqual(discover('<a href="/ru/articles/123/">a</a>','habr','https://habr.com/ru/articles/'),['https://habr.com/ru/articles/123/'])
        self.assertIsNone(article_url('https://evil.example/ru/articles/123/'))
if __name__=='__main__': unittest.main()