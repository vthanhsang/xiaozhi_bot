_MESSAGES = {
    "vi": {
        "overspeed": "Cảnh báo, bạn đang chạy {value} ki lô mét trên giờ, vượt quá tốc độ cho phép.",
        "battery": "Pin sắp hết, chỉ còn {value} phần trăm.",
    },
    "en": {
        "overspeed": "Warning, you are driving at {value} kilometers per hour, over the speed limit.",
        "battery": "Battery low, only {value} percent remaining.",
    },
}
 
 
def alert_text(obj: dict, lang: str) -> str | None:
    template = _MESSAGES["en" if lang == "en" else "vi"].get(obj.get("kind"))
    value = obj.get("value")
    if template is None or not isinstance(value, int):
        return None
    return template.format(value=value)
 