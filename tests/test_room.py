"""Room in memory across the two engines: a GGUF model and MLX models must fit together, or one gives way."""

from orchard.serve.room import Room

GB = 10**9


class Mlx:
    def __init__(self, loaded):
        self.loaded, self.unloaded = list(loaded), []

    def status(self):
        return {"loaded": list(self.loaded)}

    def unload(self, name):
        self.unloaded.append(name)
        self.loaded.remove(name)


class Gguf:
    def __init__(self, loaded=None, size=0):
        self.loaded, self.loaded_bytes, self.stopped = loaded, size, False

    def status(self):
        return {"loaded": [self.loaded] if self.loaded else []}

    def stop(self):
        self.stopped, self.loaded, self.loaded_bytes = True, None, 0


SIZES = {"qwen-35b": 20 * GB, "tiny": 1 * GB}


def room(mlx, gguf, budget=24 * GB):
    return Room(budget=lambda: budget, mlx=mlx, gguf=gguf, mlx_size=SIZES.get)


def test_the_studio_case_a_big_mlx_model_stops_llama_cpp_first():
    gguf = Gguf("qwen-27b-gguf", 19 * GB)
    room(Mlx([]), gguf).before_mlx("qwen-35b")
    assert gguf.stopped


def test_a_small_mlx_model_loads_next_to_llama_cpp():
    gguf = Gguf("qwen-4b-gguf", 3 * GB)
    room(Mlx([]), gguf).before_mlx("tiny")
    assert not gguf.stopped


def test_a_big_gguf_model_frees_the_mlx_models_first():
    mlx = Mlx(["qwen-35b"])
    room(mlx, Gguf()).before_gguf("qwen-27b-gguf", 19 * GB)
    assert mlx.unloaded == ["qwen-35b"]


def test_a_gguf_model_already_loaded_frees_nothing():
    mlx = Mlx(["qwen-35b"])
    room(mlx, Gguf("qwen-27b-gguf", 19 * GB)).before_gguf("qwen-27b-gguf", 19 * GB)
    assert mlx.unloaded == []


def test_unknown_memory_never_frees_anything():
    gguf = Gguf("qwen-27b-gguf", 19 * GB)
    room(Mlx([]), gguf, budget=None).before_mlx("qwen-35b")
    assert not gguf.stopped


def test_an_mlx_model_still_loading_counts_as_held():
    # Asked for a moment ago: the engine does not list it yet, but it will be in memory soon.
    mlx, gguf = Mlx([]), Gguf()
    r = room(mlx, gguf)
    r.before_mlx("qwen-35b")
    mlx.unload = lambda name: mlx.unloaded.append(name)
    r.before_gguf("qwen-27b-gguf", 19 * GB)
    assert mlx.unloaded == ["qwen-35b"]
