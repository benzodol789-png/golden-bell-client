"""Select exactly one current employee row for local source configuration."""


def selected_target(state, sid):
    if not isinstance(state, dict) or not state.get("connected") or not state.get("room"):
        return None
    data = state.get("members_cache")
    if not isinstance(data, dict) or data.get("room") != state["room"]:
        return None
    members, offline = data.get("members", []), data.get("offline", [])
    if not isinstance(members, list) or not isinstance(offline, list):
        return None
    if sum(isinstance(m, dict) and m.get("sid") == sid for m in members + offline) != 1:
        return None
    rows = [m for m in members if isinstance(m, dict) and m.get("sid") == sid and not m.get("offline")]
    if len(rows) != 1 or not isinstance(sid, str) or not sid or sid.startswith("orphan:"):
        return None
    name = rows[0].get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    name = name.strip()
    same_name = [m for m in members + offline if isinstance(m, dict)
                 and str(m.get("name", "")).strip().casefold() == name.casefold()]
    if len(same_name) != 1:
        return None
    return {"name": name, "identity": sid, "room": state["room"]}


def target_is_current(state, target):
    if not isinstance(target, dict):
        return False
    current = selected_target(state, target.get("identity"))
    return current is not None and current == target
