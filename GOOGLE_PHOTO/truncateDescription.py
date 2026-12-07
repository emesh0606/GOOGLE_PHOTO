def truncate_description(description: str, max_units: int = 999) -> str:
    """Google Photos API用に説明文を文字幅（全角2、半角1）で切り詰める"""

    if not description or len(description) <= max_units // 2:
        return description

    result = []
    count = 0
    for char in description:
        unit = 2 if ord(char) > 0x7F else 1
        if count + unit > max_units:
            break
        result.append(char)
        count += unit

    truncated = "".join(result)
    if len(truncated) < len(description):
        if count <= max_units - 3:
            truncated = truncated.rstrip() + "..."
        else:
            truncated = truncated[:-3].rstrip() + "..."
    return truncated
