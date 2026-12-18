"""Public model names and deterministic input-based workflow selection."""
from fastapi import HTTPException

# Order determines the default among equally compatible workflows.
MODELS = {
    "qwen-image-edit-2509": ("Qwen Image Edit 2509", ("qwen-role-v1",)),
    "minimax-h3": ("MiniMax H3", ("h3-text-quality-v1", "h3-quality-v1",
                                   "h3-text-v1", "h3-i2v-v1", "h3-reference-video-v1")),
    "wan-2.2": ("Wan 2.2", ("wan-text-v1", "wan14-quality-v1", "wan-i2v-v1", "wan14-fast-v1")),
    "qwen-image-2.1": ("Qwen Image 2.1 Turbo", ("qwen21-text-v1", "qwen21-edit-v1")),
    "flux-3-image-klein": ("FLUX 3 Image Klein", ("flux3-text-v1", "flux3-edit-v1")),
    "minimax-h3-image": ("MiniMax H3 Image", ("h3-image-text-v1", "h3-image-edit-v1")),
    "image2.6": ("image2.6", ("codex-image-v1", "codex-edit-v1")),
}
PUBLIC_ID = {pid: model for model, (_, ids) in MODELS.items() for pid in ids}
CAPABILITY_FIELDS = ("kind", "resolutions", "size_options", "defaults", "input_modes",
                     "sampling", "max_seconds", "resolution_max_seconds")

def catalog(presets):
    visible = {p["id"]: p for p in presets}
    result = []
    for mid, (name, ids) in MODELS.items():
        options = [visible[i] for i in ids if i in visible]
        if not options:
            continue
        kinds = list(dict.fromkeys(p["kind"] for p in options))
        capabilities = []
        for p in options:
            entry = {k: p[k] for k in CAPABILITY_FIELDS if k in p}
            if entry not in capabilities:
                capabilities.append(entry)
        result.append(dict(id=mid, name=name, kinds=kinds, capabilities=capabilities,
                           output="video" if kinds[0].endswith("video") else "image"))
    return result

def resolve(body, visible, platform):
    if body.preset not in MODELS:
        return body  # Existing clients may still send a concrete workflow ID.
    by_id = {p["id"]: p for p in visible}
    choices = [by_id[i] for i in MODELS[body.preset][1] if i in by_id]
    if not choices:
        raise HTTPException(403, "当前账号无法使用此模型")
    images = body.image_ids or ([body.image_id] if body.image_id else [])
    multimodal = bool(body.video_ids or body.video_id or body.audio_ids or body.input_mode == "video_reference")
    errors = []
    for p in choices:
        if bool(p.get("reference_video")) != multimodal:
            continue
        if not multimodal and p["kind"].startswith("img") != bool(images):
            continue
        modes = p["input_modes"]
        mode = body.input_mode
        if modes:
            valid_modes = [m["id"] for m in modes if m["min"] <= len(images) <= m["max"]]
            if mode is None:
                # Role transfer and first/last frames are opt-in effects.
                mode = next((m for m in ("reference", "omni", "video_reference") if m in valid_modes), None)
            if mode not in valid_modes:
                continue
        elif mode and mode != "text":
            continue
        params = {**p["defaults"], **body.model_dump(exclude_unset=True)}
        if mode:
            params["input_mode"] = mode
        try:
            if p["engine"] == "codex":
                platform.subscription.settings(params)
                if body.steps is not None:
                    raise ValueError("此模型不接受采样步数")
            else:
                platform.resolve_settings(p["id"], params)
                platform.validate_references(p["id"], params, images)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        return body.model_copy(update={"preset": p["id"], **({"input_mode": mode} if mode else {})})
    raise HTTPException(400, errors[0] if errors else "此模型不支持所给参考素材或输入模式，请查看模型能力")
