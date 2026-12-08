import pytest

from orchard.install.links import parse_link


@pytest.mark.parametrize("text,repo,rev", [
    ("mlx-community/Qwen3-0.6B-4bit", "mlx-community/Qwen3-0.6B-4bit", None),
    ("  mlx-community/Qwen3-0.6B-4bit  ", "mlx-community/Qwen3-0.6B-4bit", None),
    ("org/name@abc123", "org/name", "abc123"),
    ("https://huggingface.co/org/name", "org/name", None),
    ("https://huggingface.co/org/name/", "org/name", None),
    ("https://huggingface.co/org/name?library=mlx", "org/name", None),
    ("https://huggingface.co/org/name/tree/main", "org/name", "main"),
    ("https://huggingface.co/org/name/tree/v1.0/sub/dir", "org/name", "v1.0"),
    ("https://huggingface.co/org/name/blob/main/config.json", "org/name", "main"),
    ("https://hf.co/org/name", "org/name", None),
    ("huggingface.co/org/name", "org/name", None),
])
def test_parse_link(text, repo, rev):
    link = parse_link(text)
    assert (link.repo_id, link.revision) == (repo, rev)


@pytest.mark.parametrize("text,word", [
    ("", "paste"),
    ("https://huggingface.co/datasets/org/data", "dataset"),
    ("https://huggingface.co/spaces/org/app", "Space"),
    ("https://example.com/org/name", "Hugging Face"),
    ("just-one-word", "org/name"),
    ("org/name/../../etc", "org/name"),
    ("https://huggingface.co/org", "org/name"),
])
def test_parse_link_rejects(text, word):
    with pytest.raises(ValueError, match=word):
        parse_link(text)
