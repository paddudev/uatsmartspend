"""Finds the help article (cody/help/*.md) that best answers a "how do I ..." question.

Each article starts with a small YAML header:
    ---
    title: Update or reset your profile
    keywords: profile edit update reset ...
    link: {label: Users, to: /app/account}      # optional
    ---
followed by the answer in markdown. Adding an article needs no retraining: the search index is
rebuilt from the files whenever they change.
"""

from dataclasses import dataclass
from pathlib import Path

import yaml
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from cody.nlu import normalize

HELP_DIR = Path(__file__).resolve().parent / "help"
# Below this similarity no article is a convincing match.
MIN_SCORE = 0.1
# Words that appear in almost every how-to question and say nothing about the topic.
FILLER = {"how", "do", "i", "can", "to", "the", "a", "an", "my", "me", "is", "what", "where", "steps",
          "step", "want", "please", "in", "on", "of", "for", "smartspend", "it", "are", "does", "should",
          "guide", "explain", "procedure", "way", "with", "and", "or", "am", "be", "you", "cody", "tell"}


@dataclass
class Article:
    slug: str
    title: str
    keywords: str
    body: str
    link: dict | None


def load_articles(directory: Path = HELP_DIR) -> list[Article]:
    articles = []
    for path in sorted(directory.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        _, header, body = text.split("---", 2)
        meta = yaml.safe_load(header) or {}
        articles.append(Article(slug=path.stem, title=meta["title"], keywords=meta.get("keywords", ""),
                                body=body.strip(), link=meta.get("link")))
    return articles


def _query_terms(text: str) -> str:
    return " ".join(w for w in normalize(text).split() if w not in FILLER)


class HelpIndex:
    def __init__(self, articles: list[Article]):
        self.articles = articles
        # Title and keywords count three times as much as the body.
        docs = [normalize(" ".join([a.title] * 3 + [a.keywords] * 3 + [a.body])) for a in articles]
        self.vectorizer = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, stop_words=sorted(FILLER))
        self.matrix = self.vectorizer.fit_transform(docs)

    def search(self, question: str, limit: int = 3) -> list[tuple[Article, float]]:
        terms = _query_terms(question)
        if not terms:
            return []
        scores = cosine_similarity(self.vectorizer.transform([terms]), self.matrix)[0]
        order = scores.argsort()[::-1][:limit]
        return [(self.articles[i], float(scores[i])) for i in order if scores[i] > 0]


_cache: dict = {}


def index() -> HelpIndex:
    stamp = tuple((p.name, p.stat().st_mtime_ns) for p in sorted(HELP_DIR.glob("*.md")))
    if _cache.get("stamp") != stamp:
        _cache["index"] = HelpIndex(load_articles())
        _cache["stamp"] = stamp
    return _cache["index"]
