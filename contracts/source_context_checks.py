"""Independent arithmetic for trusted E01 fixtures. Returns no media capability."""
from e01_checks import require, same


def one(rows, key, value, reason):
    matches = [row for row in rows if row[key] == value]
    require(len(matches) == 1, reason)
    return matches[0]


def locate(data, project, transcript, anchor, word_id=None):
    """Check a saved selection against live context before deriving project time."""
    require(anchor["projectId"] == project["projectId"] == data["project"]["projectId"],
            "PROJECT")
    require(anchor["revision"] == project["revision"], "REVISION")
    source, asset = anchor["sourceId"], anchor["assetId"]
    item = one(data["imports"], "sourceId", source, "BINDING")
    require(item["assetId"] == asset, "BINDING")
    saved = one(data["saved"], "assetId", asset, "ACCESS")
    current = one(data["current"], "assetId", asset, "ACCESS")
    require(current.get("canRead") is True, "ACCESS")
    for key in ("permissionVersion", "verificationEpoch"):
        same(current.get(key), saved[key], "ACCESS")
    same(current.get("verification"), dict(assetId=asset, stage="verify",
                                          state="succeeded", usable=True), "ACCESS")
    clip = one(project["clips"], "id", anchor["clipId"], "INSTANCE")
    require(clip["assetId"] == source, "INSTANCE")
    cues = [row for row in transcript["references"] if row["clipId"] == clip["id"]]
    refs = {row["transcriptRef"] for row in cues}
    require(refs == {anchor["transcriptRef"]} and bool(anchor["transcriptRef"]), "TRANSCRIPT")

    lo, hi = clip["inUs"], clip["outUs"]
    begin, end = lo, hi
    if word_id is not None:
        require(any(word_id in cue["wordIds"] for cue in cues), "WORD")
        words = [w for w in transcript["words"] if w["transcriptRef"] == anchor["transcriptRef"]]
        word = one(words, "id", word_id, "WORD")
        if "begin" in word or "end" in word:
            begin, end = word.get("begin"), word.get("end")
    require(type(begin) is type(end) is int and 0 <= begin < end <= item["durationUs"], "RANGE")
    if begin < lo or end > hi:
        return "source-only"
    offset = clip["startUs"] - lo
    return begin + offset, end + offset
