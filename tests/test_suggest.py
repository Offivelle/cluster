"""Suggested models: popular on Hugging Face, one per family, with fit and speed for each of your Macs."""

from orchard import advisor, suggest

GB = 10**9
MACS = [{"name": "Mac mini", "url": None, "chip": "Apple M4 Pro", "gpu_memory_bytes": 18 * GB},
        {"name": "Mac Studio", "url": "http://studio.local:7420", "chip": "Apple M2 Max", "gpu_memory_bytes": 24 * GB}]


def test_sparse_models_are_estimated_by_their_active_part():
    dense = advisor.estimate_tokens_per_second("Apple M2 Max", 20 * GB, "org/Big-32B-4bit")
    sparse = advisor.estimate_tokens_per_second("Apple M2 Max", 20 * GB, "mlx-community/Qwen3.6-35B-A3B-4bit")
    assert dense < 20 and 80 <= sparse <= 140  # measured: 106 tokens a second on this Mac Studio


def test_one_per_family_four_bit_preferred():
    names = ["mlx-community/Qwen3-8B-8bit", "mlx-community/Qwen3-8B-4bit", "mlx-community/Qwen3-8B-bf16",
             "mlx-community/gemma-3-12b-it-4bit", "mlx-community/gemma-3-12b-it-qat-4bit"]
    assert suggest.one_per_family(names) == ["mlx-community/Qwen3-8B-4bit", "mlx-community/gemma-3-12b-it-4bit"]


def test_suggestions_show_fit_per_mac_and_skip_what_fits_nowhere():
    lists = {"chat": ["mlx-community/Small-4B-4bit", "mlx-community/Huge-400B-4bit", "mlx-community/Mid-30B-4bit"]}
    sizes = {"mlx-community/Small-4B-4bit": 2.3 * GB, "mlx-community/Huge-400B-4bit": 220 * GB, "mlx-community/Mid-30B-4bit": 19 * GB}
    found = suggest.build(MACS, installed={"mlx-community/Small-4B-4bit"},
                          lister=lambda group: lists.get(group["key"], []), sizer=lambda repo: sizes[repo],
                          groups=[{"key": "chat", "title": "Chat"}])
    items = found[0]["items"]
    assert [i["repo_id"] for i in items] == ["mlx-community/Small-4B-4bit", "mlx-community/Mid-30B-4bit"]
    small, mid = items
    assert small["installed"] and all(m["verdict"] == "fits" for m in small["macs"])
    assert [m["verdict"] for m in mid["macs"]] == ["too big", "fits"]  # 19 GB needs about 22.9 GB


def test_known_sparse_families_without_it_in_the_name():
    assert advisor.estimate_tokens_per_second("Apple M2 Max", int(12.1 * GB), "mlx-community/gpt-oss-20b-MXFP4-Q8") > 60


def test_picture_models_never_suggested_across_macs_and_show_no_word_speed():
    found = suggest.build(MACS, set(), lister=lambda g: ["mflux-community/huge-image-q4", "mflux-community/small-image-q4"],
                          sizer=lambda r: 30 * GB if "huge" in r else 5 * GB,
                          groups=[{"key": "pictures", "kind": "image", "title": "Pictures"}])
    items = found[0]["items"]
    assert [i["repo_id"] for i in items] == ["mflux-community/small-image-q4"]
    assert all(m["tokens_per_second"] is None for m in items[0]["macs"])
