"""촬영 기기 대조: 사진 기록의 기종을 제보한 휴대폰, 처음 보낸 사진의 기종과 맞춰 본다."""
from __future__ import annotations

from typing import Any

from .metadata_checks import item

DIFF_UPLOADER = -10   # 제보한 휴대폰과 다른 회사 기기로 찍힌 사진(남에게 받은 사진일 수 있음)
DIFF_PARENT = -15     # 원본 요청에 처음 사진과 다른 기종의 사진이 옴

_BRANDS = {"apple": "Apple", "samsung": "Samsung", "google": "Google", "lge": "LG", "lg electronics": "LG",
           "xiaomi": "Xiaomi", "huawei": "Huawei", "sony": "Sony", "oneplus": "OnePlus", "motorola": "Motorola"}


def brand(make: str | None) -> str | None:
    if not make:
        return None
    m = make.strip().lower()
    return _BRANDS.get(m, make.strip())


def label(make: str | None, model: str | None) -> str | None:
    b = brand(make)
    if not b and not model:
        return None
    if b and model and model.lower().startswith(b.lower()):
        return model
    return " ".join(x for x in (b, model) if x)


def uploader_phone(ua_device: str | None) -> str | None:
    """웹 앱의 '{OS} · {브라우저}' 표기에서 휴대폰 종류만 뽑는다. PC 업로드는 대조하지 않는다."""
    os_ = (ua_device or "").split(" · ")[0]
    return {"iPhone": "Apple", "iPad": "Apple", "Android": "Android"}.get(os_)


def check(facts: dict[str, Any], uploader: str | None = None,
          parent: dict[str, Any] | None = None) -> tuple[list[dict], dict[str, Any]]:
    make, model = facts.get("make"), facts.get("model")
    b = brand(make)
    info: dict[str, Any] = {"recorded": label(make, model), "software": facts.get("software"),
                            "taken_at": facts.get("taken_at"), "gps": bool(facts.get("gps")), "uploader": uploader}
    items: list[dict] = []

    phone = uploader_phone(uploader)
    if phone and b:
        differs = (phone == "Apple") != (b == "Apple")
        info["uploader_match"] = not differs
        if differs:
            items.append(item("device_uploader", "제보한 휴대폰과 다른 기기로 찍힌 사진", DIFF_UPLOADER, "정황",
                              f"사진 기록 {label(make, model)} / 제보한 기기 {uploader}. "
                              "남에게 받거나 내려받은 사진일 수 있습니다."))

    if parent is not None:
        p_label = label(parent.get("make"), parent.get("model"))
        info["parent"] = p_label
        if p_label and label(make, model):
            same = brand(parent.get("make")) == b and (parent.get("model") or "") == (model or "")
            info["parent_match"] = same
            if not same:
                items.append(item("device_parent", "원본 요청에 처음 사진과 다른 기종의 사진이 옴", DIFF_PARENT, "정황",
                                  f"처음 사진 {p_label} / 보낸 원본 {label(make, model)}"))
            else:
                items.append(item("device_parent_same", "처음 사진과 같은 기종", 0, "참고", p_label))
        elif label(make, model):
            items.append(item("device_parent_new", "원본에서 촬영 기종 확인", 0, "참고",
                              f"처음 사진에는 기종 기록이 없었고, 보낸 원본은 {label(make, model)}입니다."))
    return items, info
