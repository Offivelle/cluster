from orchard import advisor

GB = 10**9
MINI = {"name": "mini", "chip": "Apple M4 Pro", "gpu_memory_bytes": 18 * GB}
STUDIO = {"name": "studio", "chip": "Apple M2 Max", "gpu_memory_bytes": 24 * GB}


def verdicts(size):
    return {v["name"]: v["verdict"] for v in advisor.advise(size, [MINI, STUDIO])["macs"]}


def test_small_model_fits_everywhere():
    assert verdicts(4 * GB) == {"mini": "fits", "studio": "fits"}


def test_medium_model_fits_only_the_bigger_mac():
    assert verdicts(18 * GB) == {"mini": "too big", "studio": "fits"}


def test_model_that_needs_both_macs():
    result = advisor.advise(30 * GB, [MINI, STUDIO])
    assert {v["verdict"] for v in result["macs"]} == {"too big"}
    assert result["together"] == "fits across your Macs together (slower, experimental)"


def test_model_too_big_for_everything():
    assert advisor.advise(170 * GB, [MINI, STUDIO])["together"] == "too big for all your Macs together"


def test_single_mac_never_suggests_splitting():
    assert advisor.advise(30 * GB, [MINI])["together"] == "too big for this Mac"


def test_speed_estimate_scales_with_chip_and_size():
    fast = advisor.estimate_tokens_per_second("Apple M2 Max", 4 * GB)
    slow = advisor.estimate_tokens_per_second("Apple M2 Max", 20 * GB)
    assert fast > slow > 0
    assert advisor.estimate_tokens_per_second("Apple M4 Pro", 20 * GB) < slow  # less memory bandwidth
    assert advisor.estimate_tokens_per_second("Some Future Chip", 4 * GB) is None


def test_ultra_and_max_are_not_confused_with_base_chip():
    assert advisor.bandwidth_gb_s("Apple M3 Ultra") == 800
    assert advisor.bandwidth_gb_s("Apple M4 Max") > advisor.bandwidth_gb_s("Apple M4 Pro") > advisor.bandwidth_gb_s("Apple M4")


def test_memory_needed_adds_headroom():
    assert advisor.memory_needed(10 * GB) > 10 * GB


# --- the run plan: solo, pipeline, or tensor (from measured multi-Mac results) ---

def plan(size, macs=(MINI, STUDIO), name=None):
    return advisor.advise(size, list(macs), name)["plan"]


def test_a_model_that_fits_runs_alone_on_the_fastest_mac():
    p = plan(4 * GB)
    assert p["mode"] == "solo"
    assert p["mac"] == "studio"  # M2 Max has more memory bandwidth than M4 Pro
    assert "faster" in p["reason"].lower() or "one mac" in p["reason"].lower()


def test_fits_only_the_bigger_mac_still_runs_alone_there():
    p = plan(18 * GB)
    assert p["mode"] == "solo" and p["mac"] == "studio"


def test_too_big_for_either_mac_splits_by_layers_equally():
    p = plan(26 * GB, name="Mixtral-8x7B")
    assert p["mode"] == "pipeline"
    shares = {s["name"]: s["share"] for s in p["shares"]}
    assert shares == {"mini": 0.5, "studio": 0.5}  # mlx-lm gives each Mac an equal share
    assert p["try_tensor"] is False  # mixture of experts, and under the size where tensor pays off


def test_split_is_limited_by_the_smaller_mac():
    # 34 GB needs about 40 GB with headroom: 20 GB a side does not fit the 18 GB Mac.
    assert plan(34 * GB)["mode"] == "too_big"


def test_big_dense_model_whose_halves_fit_is_worth_trying_tensor():
    big = [dict(MINI, gpu_memory_bytes=40 * GB), dict(STUDIO, gpu_memory_bytes=48 * GB)]
    p = plan(50 * GB, big, name="Qwen3-32B-8bit")
    assert p["mode"] == "pipeline" and p["try_tensor"] is True


def test_moe_models_never_suggest_tensor():
    big = [dict(MINI, gpu_memory_bytes=40 * GB), dict(STUDIO, gpu_memory_bytes=48 * GB)]
    assert plan(50 * GB, big, name="Qwen3.6-35B-A3B-8bit")["try_tensor"] is False


def test_too_big_for_both_suggests_a_smaller_version():
    p = plan(170 * GB)
    assert p["mode"] == "too_big" and "smaller" in p["reason"].lower()


def test_one_mac_cannot_split():
    p = plan(30 * GB, [MINI])
    assert p["mode"] == "too_big"


def test_three_macs_split_three_ways_when_needed():
    third = {"name": "third", "chip": "Apple M4 Pro", "gpu_memory_bytes": MINI["gpu_memory_bytes"]}
    p = plan(40 * GB, macs=(MINI, STUDIO, third))
    assert p["mode"] == "pipeline" and len(p["shares"]) == 3


def test_a_small_third_mac_is_left_out_rather_than_blocking_a_split():
    # An equal share each: a tiny Mac would cap every share, so use only the Macs that can carry it.
    tiny = {"name": "tiny", "chip": "Apple M2", "gpu_memory_bytes": 5 * GB}
    p = plan(26 * GB, macs=(MINI, STUDIO, tiny))
    assert p["mode"] == "pipeline"
    assert {s["name"] for s in p["shares"]} == {"mini", "studio"}
