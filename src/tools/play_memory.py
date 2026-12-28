"""What a lesson's game was and what the learner picked in it, for the tutor and for the next game (#298).

The page sends positions only: [scene, choice]. The words come from the game the server itself saved.
"""

from __future__ import annotations

from src.schemas import FirstTry, Play


def kept(play: Play, step_number: int) -> dict:
    """The part of a game worth saving with the session: its words, without its pictures."""
    return {"step": step_number, "title": play.title, "role": play.role, "picks": [],
            "scenes": [{"name": b.name, "says": b.says, "situation": b.situation,
                        "choices": [{"text": o.text, "right": o.right, "happens": o.happens} for o in b.options]}
                       for b in play.beats]}


def added(game: dict | None, play: Play, step_number: int) -> dict:
    """The same game with the scenes of its next round. What was already picked stays."""
    new = kept(play, step_number) | ({"tried_first": True} if isinstance(play, FirstTry) else {})
    return {**game, "scenes": game["scenes"] + new["scenes"]} if game and game["step"] == step_number else new


def take_picks(game: dict | None, step_number: int, picks: list[tuple[int, int]]) -> None:
    """Save what the learner picked so far. Picks for another game, or for things it doesn't have, are dropped."""
    if not game or game["step"] != step_number:
        return
    scenes = game["scenes"]
    good = [[s, c] for s, c in picks if s < len(scenes) and c < len(scenes[s]["choices"])]
    # The page sends all its picks each time, and starts over when it is reopened: what is already saved stays first.
    game["picks"] = [list(p) for p in dict.fromkeys((s, c) for s, c in game["picks"] + good)]


def told(game: dict | None) -> str:
    """The game and the picks as plain lines, or "" when the lesson had no game."""
    if not game:
        return ""
    head = f"The game shown with this lesson: \"{game['title']}\". {game['role']}"
    if not game["picks"]:
        return f"{head}\nThe learner has not played it, as far as we know."
    lines = [head]
    for i, scene in enumerate(game["scenes"]):
        picked = [scene["choices"][c] for s, c in game["picks"] if s == i]
        if not picked:
            lines.append(f"Scene {i + 1}: not reached.")
            continue
        first, rest = picked[0], picked[1:]
        early = " (played before the explanation, and most get it wrong)" if i == 0 and game.get("tried_first") else ""
        lines.append(f"Scene {i + 1}{early}: {scene['name']} said \"{scene['says']}\" {scene['situation']}\n"
                     f"  First pick ({'right' if first['right'] else 'wrong'}): {first['text']} What it caused: {first['happens']}")
        if not first["right"]:
            found = next((p for p in rest if p["right"]), None)
            lines.append(f"  Got it right later with: {found['text']}" if found else "  Has not found the right choice yet.")
    return "\n".join(lines)
