"""Qwen3-VL constrained to one observed slot plus a wait, or no input."""

import numpy as np
from mm import Prepared, lib
from PIL import Image


def encode(model, image):
    prompt = (
        "On this screen, click Continue. If Continue is A output AG. "
        "If Continue is B output BG. If neither, output GG. Output only the code."
    )
    rgb = np.asarray(
        Image.fromarray(image).resize((320, 160), Image.Resampling.LANCZOS)
    )
    return Prepared(
        model,
        rgb,
        "<|im_start|>user\n",
        "\n" + prompt + "<|im_end|>\n<|im_start|>assistant\n",
    )


def predict(model, prepared):
    # Independent visual classifications. The model holds no execution authority.
    lib.mm_reset_frame(model.ptr)
    prepared.insert()
    ranking = model.peek("AG", "BG", "GG")
    token = max(ranking["scores"], key=ranking["scores"].get)
    (token_id,) = model.tok(token)
    model.commit(token_id)
    return {"token": token, "id": token_id, "ranking": ranking}
