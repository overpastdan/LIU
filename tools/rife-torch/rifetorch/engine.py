"""Persistent PyTorch RIFE 4.26 / 4.26-heavy engine (model loaded once, frames + encodings cached on the GPU).

Network code + weights: HolyWu/vs-rife (MIT), originally hzwer/Practical-RIFE (MIT).
usage:
    from rifetorch.engine import RIFE
    r = RIFE("4.26.heavy")            # fp16 on CUDA
    out = r.interpolate(key0, img0, key1, img1, t)   # img: HxWx3 uint8 numpy (RGB), t in (0,1) -> uint8 numpy
"""
import os
from collections import OrderedDict

import numpy as np
import torch
import torch.nn.functional as F

MODEL_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "models")


class RIFE:
    def __init__(self, model="4.26.heavy", fp16=True, device="cuda", cache_frames=6):
        if model == "4.26.heavy":
            from .IFNet_HDv3_v4_26_heavy import Head, IFNet
        elif model == "4.26":
            from .IFNet_HDv3_v4_26 import Head, IFNet
        else:
            raise ValueError(model)
        self.device = torch.device(device)
        self.dtype = torch.half if fp16 else torch.float
        sd = torch.load(os.path.join(MODEL_DIR, f"flownet_v{model}.pkl"), map_location="cpu", weights_only=True)
        sd = {k.replace("module.", ""): v for k, v in sd.items() if "module." in k}
        self.flownet = IFNet(1.0, False)
        self.flownet.load_state_dict(sd, strict=False)
        self.flownet.eval().to(self.device, self.dtype)
        self.encode = Head()
        self.encode.load_state_dict({k.replace("encode.", ""): v for k, v in sd.items() if "encode." in k})
        self.encode.eval().to(self.device, self.dtype)
        self.modulo = 64
        self.cache = OrderedDict()
        self.cache_frames = cache_frames
        self.shape = None

    def _setup(self, h, w):
        pw = -(-w // self.modulo) * self.modulo
        ph = -(-h // self.modulo) * self.modulo
        self.shape, self.pad = (h, w, ph, pw), (0, pw - w, 0, ph - h)
        d = self.device
        self.tenFlow_div = torch.tensor([(pw - 1.0) / 2.0, (ph - 1.0) / 2.0], dtype=torch.float, device=d)
        hor = torch.linspace(-1.0, 1.0, pw, dtype=torch.float, device=d).view(1, 1, 1, pw).expand(-1, -1, ph, -1)
        ver = torch.linspace(-1.0, 1.0, ph, dtype=torch.float, device=d).view(1, 1, ph, 1).expand(-1, -1, -1, pw)
        self.grid = torch.cat([hor, ver], 1)
        self.cache.clear()

    @torch.inference_mode()
    def _get(self, key, img):
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        t = torch.from_numpy(np.ascontiguousarray(img)).to(self.device, non_blocking=True)
        t = t.permute(2, 0, 1).unsqueeze(0).to(self.dtype).div_(255.0)
        if any(self.pad):
            t = F.pad(t, self.pad)
        entry = (t, self.encode(t))
        self.cache[key] = entry
        while len(self.cache) > self.cache_frames:
            self.cache.popitem(last=False)
        return entry

    @torch.inference_mode()
    def interpolate_t(self, key0, x0, key1, x1, t):
        """GPU-tensor version: x0/x1 are (1,3,H,W) tensors in [0,1] already on the device; returns (1,3,H,W) in [0,1]."""
        h, w = x0.shape[2:]
        if self.shape is None or self.shape[:2] != (h, w):
            self._setup(h, w)

        def get(key, x):
            if key in self.cache:
                self.cache.move_to_end(key)
                return self.cache[key]
            p = x.to(self.dtype)
            if any(self.pad):
                p = F.pad(p, self.pad)
            entry = (p, self.encode(p))
            self.cache[key] = entry
            while len(self.cache) > self.cache_frames:
                self.cache.popitem(last=False)
            return entry

        i0, f0 = get(key0, x0)
        i1, f1 = get(key1, x1)
        ph, pw = self.shape[2:]
        ts = torch.full([1, 1, ph, pw], float(t), dtype=self.dtype, device=self.device)
        return self.flownet(i0, i1, ts, self.tenFlow_div, self.grid, f0, f1)[:, :, :h, :w].clamp(0, 1)

    @torch.inference_mode()
    def interpolate(self, key0, img0, key1, img1, t):
        h, w = img0.shape[:2]
        if self.shape is None or self.shape[:2] != (h, w):
            self._setup(h, w)
        i0, f0 = self._get(key0, img0)
        i1, f1 = self._get(key1, img1)
        ph, pw = self.shape[2:]
        ts = torch.full([1, 1, ph, pw], float(t), dtype=self.dtype, device=self.device)
        out = self.flownet(i0, i1, ts, self.tenFlow_div, self.grid, f0, f1)
        out = out[:, :, :h, :w].clamp_(0, 1).mul_(255.0).round_()
        return out[0].permute(1, 2, 0).to(torch.uint8).cpu().numpy()
