"""Turns the two models that change the timbre of a voice into ONNX, so that Argos needs neither torch nor their code.

    python export_timbre.py <wavlm-large folder> <copy of github.com/bshall/knn-vc> <prematch_g_02500000.pt> <output folder>

Needs torch, transformers and onnx. The output folder is `timbre`, next to the other voice models."""
import json
import sys
from pathlib import Path

import torch
from transformers import WavLMModel

LAYER = 6  # where kNN-VC looks at the voice


class Features(torch.nn.Module):
    def __init__(self, folder):
        super().__init__()
        self.model = WavLMModel.from_pretrained(folder, local_files_only=True, attn_implementation="eager").eval()
        self.model.encoder.layers = self.model.encoder.layers[:LAYER + 1]  # the last one is only so that this is not normalized

    def forward(self, sound):
        return self.model(sound, output_hidden_states=True).hidden_states[LAYER]


def main(wavlm, code, weights, out):
    sys.path.insert(0, str(Path(code).resolve()))
    from hifigan.models import Generator
    from hifigan.utils import AttrDict

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    vocoder = Generator(AttrDict(json.loads((Path(code) / "hifigan/config_v1_wavlm.json").read_text())))
    vocoder.load_state_dict(torch.load(weights, map_location="cpu", weights_only=True)["generator"])
    vocoder.eval()
    vocoder.remove_weight_norm()
    with torch.inference_mode():
        torch.onnx.export(Features(wavlm), (torch.randn(1, 48000) * 0.05,), str(out / "features.onnx"), dynamo=False, opset_version=17,
                          input_names=["sound"], output_names=["features"], dynamic_axes={"sound": {1: "n"}, "features": {1: "t"}})
        torch.onnx.export(vocoder, (torch.randn(1, 100, 1024),), str(out / "vocoder.onnx"), dynamo=False, opset_version=17,
                          input_names=["features"], output_names=["sound"], dynamic_axes={"features": {1: "t"}, "sound": {2: "n"}})


if __name__ == "__main__":
    main(*sys.argv[1:5])
