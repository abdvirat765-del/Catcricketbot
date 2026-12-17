import asyncio
import os
import threading
from flask import Flask
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    filters,
    ContextTypes,
)

web_app = Flask(__name__)

@web_app.route("/")
def health_check():
    return "Cricket Bot is alive and running 24/7!", 200

def start_health_server():
    port = int(os.environ.get("PORT", "10000"))
    web_app.run(host="0.0.0.0", port=port, use_reloader=False)

games = {}
dm_bowlers = {}
pending_gif_set = {}
chat_gifs = {}

SHOT_ANIMATIONS = {
    0: [
        "Bowler runs in... `•──────🏏`",
        "Batsman defends firmly... `•───🏏──`",
        "**DOT BALL (0)!** Solid defense, no run."
    ],
    1: [
        "Bowler delivers... `•──────🏏`",
        "Batsman taps and calls a quick single... `•─🏏────`",
        "**SINGLE (1)!** Quick run taken."
    ],
    2: [
        "Bowler steams in... `•──────🏏`",
        "Batsman drives into the gap and pushes hard... `•🏏─────`",
        "**TWO RUNS (2)!** Sharp running between wickets."
    ],
    3: [
        "Bowler fires it in... `•──────🏏`",
        "Batsman slices past the fielders into open space... `🏏──────`",
        "**THREE RUNS (3)!** Smart placement and hustle."
    ],
    4: [
        "Bowler pitches it up... `•──────🏏`",
        "**CRACK!** Clean timing through the infield... `💥───────`",
        "**FOUR (4)!** Races away to the boundary!"
    ],
    5: [
        "Bowler bowls hard... `•──────🏏`",
        "Fielder misses and the throw goes wide... `🎯💨───🏏`",
        "**FIVE RUNS (5)!** Wild overthrow!"
    ],
    6: [
        "Bowler delivers in the slot... `•──────🏏`",
        "**BIG SWING!** High into the air... `🌌✨────`",
        "**SIX (6)!** Huge hit all the way!"
    ],
}

BALL_LIMIT_OPTIONS = [6, 12, 18, 24, 30, 36, 42, 48, 60, 90, 120]
WICKET_OPTIONS = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]

def is_reverse_pair_no_ball(b_num: int, bowl_num: int, no_ball_on: bool) -> bool:
    if not no_ball_on:
        return False
    return (b_num == 1 and bowl_num == 6) or (b_num == 6 and bowl_num == 1)

def team_setup_kb(game: dict) -> InlineKeyboardMarkup:
    nb_label = "No-Ball (1-6 / 6-1): ON" if game["no_ball"] else "No-Ball (1-6 / 6-1): OFF"
    gif_label = "Group GIFs Permission: ON" if game["allow_gifs"] else "Group GIFs Permission: OFF"
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"Join Team A ({len(game['team_a'])})", callback_data="join_a"),
            InlineKeyboardButton(f"Join Team B ({len(game['team_b'])})", callback_data="join_b"),
        ],
        [
            InlineKeyboardButton(f"Balls: {game['balls_limit']} ▾", callback_data="menu_balls"),
            InlineKeyboardButton(f"Wickets: {game['max_wickets']} ▾", callback_data="menu_wkts"),
        ],
        [
            InlineKeyboardButton(nb_label, callback_data="toggle_nb"),
            InlineKeyboardButton(gif_label, callback_data="toggle_gifs"),
        ],
        [InlineKeyboardButton("Start Team Match (Host Only)", callback_data="start_team")]
    ])

def balls_picker_kb() -> InlineKeyboardMarkup:
    rows = []
    for i in range(0, len(BALL_LIMIT_OPTIONS), 4):
        chunk = BALL_LIMIT_OPTIONS[i:i + 4]
        rows.append([InlineKeyboardButton(f"{b} Balls", callback_data=f"set_balls_{b}") for b in chunk])
    rows.append([InlineKeyboardButton("Back to Setup", callback_data="back_setup")])
    return InlineKeyboardMarkup(rows)

def wickets_picker_kb() -> InlineKeyboardMarkup:
    rows = []
    for i in range(0, len(WICKET_OPTIONS), 5):
        chunk = WICKET_OPTIONS[i:i + 5]
        rows.append([InlineKeyboardButton(f"{w} Wkt", callback_data=f"set_wkt_{w}") for w in chunk])
    rows.append([InlineKeyboardButton("Back to Setup", callback_data="back_setup")])
    return InlineKeyboardMarkup(rows)

def format_team_setup(game: dict) -> str:
    a_names = ", ".join(game["team_a"].values()) or "None yet"
    b_names = ", ".join(game["team_b"].values()) or "None yet"
    nb_status = "ON (1-6 & 6-1 = No-Ball)" if game["no_ball"] else "OFF"
    gif_status = "ON (0-6 GIFs enabled)" if game["allow_gifs"] else "OFF (Text animation only)"
    return (
        f"**Team vs Team Match Setup**\n"
        f"• **Host:** {game['host_name']}\n"
        f"• **Balls Limit:** `{game['balls_limit']}` | **Wickets:** `{game['max_wickets']}` (Auto All-Out)\n"
        f"• **No-Ball (Team Only):** `{nb_status}` | **Uneven Teams:** Allowed\n"
        f"• **GIFs Permission:** `{gif_status}`\n"
        f"• **Controls:** Batsman types `0–6` in **Group**, Bowler types `1–6` in **Bot DM**\n\n"
        f"**Team A ({len(game['team_a'])}):** {a_names}\n"
        f"**Team B ({len(game['team_b'])}):** {b_names}"
    )

def solo_lobby_kb(game: dict) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"Join ({len(game['players'])})", callback_data="join_solo_pool")],
        [
            InlineKeyboardButton("Start 1v1 (Host)", callback_data="start_solo_1v1"),
            InlineKeyboardButton("Start Solo All (Host)", callback_data="start_solo_all"),
        ]
    ])

def format_solo_lobby(game: dict) -> str:
    names = ", ".join(game["players"].values())
    return (
        f"**Open Solo / 1v1 Lobby**\n"
        f"• **Host:** {game['host_name']}\n"
        f"• Anyone can join. Only the host can start the match.\n\n"
        f"**Joined ({len(game['players'])}):** {names}"
    )

async def send_dm_bowl_prompt(context: ContextTypes.DEFAULT_TYPE, bowler_id: int, batter_name: str, chat_id: int, note: str = ""):
    dm_bowlers[bowler_id] = chat_id
    msg = (
        f"**Your Turn to Bowl!** (Batter: **{batter_name}**)\n"
        f"{note + chr(10) if note else ''}"
        f"Type and send a number from `1` to `6` in this chat:"
    )
    try:
        await context.bot.send_message(chat_id=bowler_id, text=msg, parse_mode="Markdown")
        return True
    except Exception:
        return False

def clear_chat_bowlers(chat_id: int):
    to_remove = [uid for uid, cid in dm_bowlers.items() if cid == chat_id]
    for uid in to_remove:
        dm_bowlers.pop(uid, None)

async def play_shot_animation(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    msg_id: int,
    bat_name: str,
    bowl_name: str,
    b_num: int,
    allow_gifs: bool,
):
    configured_gif = chat_gifs.get(chat_id, {}).get(b_num)
    if allow_gifs and configured_gif:
        try:
            await context.bot.send_animation(
                chat_id=chat_id,
                animation=configured_gif,
                caption=f"**{bat_name}** vs **{bowl_name}** — Number `{b_num}`!",
                parse_mode="Markdown"
            )
            return
        except Exception:
            pass

    frames = SHOT_ANIMATIONS.get(b_num, SHOT_ANIMATIONS[1])
    for idx, frame in enumerate(frames):
        header = f"**{bat_name}** (Group) vs **{bowl_name}** (DM)\n"
        footer = "\n_Checking result..._" if idx < len(frames) - 1 else ""
        try:
            await context.bot.edit_message_text(
                chat_id=chat_id,
                message_id=msg_id,
                text=header + frame + footer,
                parse_mode="Markdown"
            )
        except Exception:
            pass
        if idx < len(frames) - 1:
            await asyncio.sleep(0.55)

async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if update.effective_chat.type == "private" and uid in dm_bowlers:
        cid = dm_bowlers[uid]
        game = games.get(cid)
        if game and game.get("mode") == "playing_team":
            bat_list = game["team_a"] if game["batting_team"] == "A" else game["team_b"]
            bowl_list = game["team_b"] if game["batting_team"] == "A" else game["team_a"]
            bat_name = bat_list[game["bat_idx"]][1]
            bowl_id, _ = bowl_list[game["bowl_idx"]]
            if bowl_id == uid:
                await update.message.reply_text(
                    f"**DM Connected!** Batter: **{bat_name}**\n"
                    f"Type and send a number from `1` to `6`:",
                    parse_mode="Markdown"
                )
                return

    await update.message.reply_text(
        "**Cricket Bot Online (24/7)**\n\n"
        "• `/team_match` — Create Team vs Team match\n"
        "• `/solo` — Create Open Solo / 1v1 lobby\n"
        "• `/setgif <0-6>` — Set custom GIF for number `0–6`\n"
        "• `/gifs` — View configured `0–6` GIFs in this chat\n"
        "• `/rules` — View match rules\n"
        "• `/cancel` — Cancel active match or lobby",
        parse_mode="Markdown"
    )

async def setgif_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id

    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text(
            "Usage: `/setgif <0-6>` (Reply to a GIF or send a GIF right after this command).",
            parse_mode="Markdown"
        )
        return

    num = int(context.args[0])
    if num < 0 or num > 6:
        await update.message.reply_text("Number must be between `0` and `6`.", parse_mode="Markdown")
        return

    replied = update.message.reply_to_message
    if replied and replied.animation:
        chat_gifs.setdefault(chat_id, {})[num] = replied.animation.file_id
        await update.message.reply_text(
            f"GIF saved for number **`{num}`** in this chat!",
            parse_mode="Markdown"
        )
        return

    loop = asyncio.get_running_loop()
    pending_gif_set[user_id] = {
        "chat_id": chat_id,
        "number": num,
        "expires_at": loop.time() + 60.0,
    }
    await update.message.reply_text(
        f"Send a GIF within 60 seconds to assign it to number **`{num}`**.",
        parse_mode="Markdown"
    )

async def gifs_status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    mapping = chat_gifs.get(chat_id, {})
    lines = []
    for n in range(0, 7):
        status = "Set (GIF)" if n in mapping else "Not set (Text animation)"
        lines.append(f"• `{n}`: {status}")
    await update.message.reply_text(
        "**GIFs Status (`0–6`) in This Chat:**\n" + "\n".join(lines),
        parse_mode="Markdown"
    )

async def gif_upload_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.animation:
        return
    user_id = update.effective_user.id
    pending = pending_gif_set.get(user_id)
    if not pending:
        return

    loop = asyncio.get_running_loop()
    if loop.time() > pending["expires_at"]:
        pending_gif_set.pop(user_id, None)
        return

    num = pending["number"]
    target_chat_id = pending["chat_id"]
    pending_gif_set.pop(user_id, None)

    chat_gifs.setdefault(target_chat_id, {})[num] = update.message.animation.file_id
    await update.message.reply_text(
        f"GIF assigned to number **`{num}`**!",
        parse_mode="Markdown"
    )

async def rules_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "**Match Rules**\n\n"
        "• **Single Active Game:** Only one active game or lobby per chat until finished or cancelled with `/cancel`.\n"
        "• **Host Start Only:** Only the match host can start the game.\n"
        "• **Typed Input:** Batsman types `0–6` in the **Group**; Bowler types `1–6` in **Bot DM**.\n"
        "• **Group GIFs Permission:** Host can toggle **Group GIFs Permission: ON/OFF** in setup; set GIFs for `0–6` via `/setgif <0-6>`.\n"
        "• **No-Ball (Team Match Only):** When `ON`, `1–6` or `6–1` is a **No-Ball** (`+1` run, no wicket, ball not counted).\n"
        "• **Auto All-Out:** Reaching `min(max_wickets, batting_team_size)` wickets triggers automatic all-out.",
        parse_mode="Markdown"
    )

async def cancel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id in games:
        del games[chat_id]
        clear_chat_bowlers(chat_id)
        await update.message.reply_text("Active match or lobby cancelled.")
    else:
        await update.message.reply_text("No active match or lobby in this chat.")

async def team_match_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id in games:
        await update.message.reply_text(
            "A game or lobby is already active in this chat. Finish it or use `/cancel` first.",
            parse_mode="Markdown"
        )
        return

    user = update.effective_user
    clear_chat_bowlers(chat_id)
    games[chat_id] = {
        "mode": "team_setup",
        "host": user.id,
        "host_name": user.first_name,
        "team_a": {user.id: user.first_name},
        "team_b": {},
        "balls_limit": 12,
        "max_wickets": 2,
        "no_ball": False,
        "allow_gifs": True,
    }
    await update.message.reply_text(
        format_team_setup(games[chat_id]),
        reply_markup=team_setup_kb(games[chat_id]),
        parse_mode="Markdown"
    )

async def solo_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id in games:
        await update.message.reply_text(
            "A game or lobby is already active in this chat. Finish it or use `/cancel` first.",
            parse_mode="Markdown"
        )
        return

    user = update.effective_user
    clear_chat_bowlers(chat_id)
    games[chat_id] = {
        "mode": "solo_lobby",
        "host": user.id,
        "host_name": user.first_name,
        "players": {user.id: user.first_name},
        "no_ball": False,
        "allow_gifs": True,
    }
    await update.message.reply_text(
        format_solo_lobby(games[chat_id]),
        reply_markup=solo_lobby_kb(games[chat_id]),
        parse_mode="Markdown"
    )

def end_or_switch_innings(game: dict, reason: str):
    cur_batting = game["batting_team"]

    if game["innings"] == 1:
        game["target"] = game["score"] + 1
        game["innings"] = 2
        game["batting_team"] = "B" if cur_batting == "A" else "A"
        game["bat_idx"] = 0
        game["bowl_idx"] = 0
        game["score"] = 0
        game["wickets"] = 0
        game["balls_bowled"] = 0
        game["bat_move"] = None
        game["bowl_move"] = None

        next_bat_list = game["team_a"] if game["batting_team"] == "A" else game["team_b"]
        next_bowl_list = game["team_b"] if game["batting_team"] == "A" else game["team_a"]
        next_bat = next_bat_list[0][1]
        next_bowl = next_bowl_list[0][1]
        eff_wkts = min(game["max_wickets"], len(next_bat_list))

        text = (
            f"**INNINGS 1 COMPLETE — {reason}!**\n"
            f"**Target for Team {game['batting_team']}:** `{game['target']}` runs "
            f"(in `{game['balls_limit']}` balls, `{eff_wkts}` wkts)\n\n"
            f"**Innings 2: Team {game['batting_team']} Batting**\n"
            f"Batsman (Type `0–6` in Group): **{next_bat}**\n"
            f"Bowler (Type `1–6` in Bot DM): **{next_bowl}**"
        )
        return False, text

    defending_team = "Team B" if cur_batting == "A" else "Team A"
    text = (
        f"**MATCH OVER — {reason}!**\n"
        f"Target `{game['target']}` not chased.\n"
        f"**{defending_team} won the match!**"
    )
    return True, text

async def resolve_team_delivery(context: ContextTypes.DEFAULT_TYPE, chat_id: int, group_msg_chat_id: int, group_msg_id: int, game: dict):
    bat_list = game["team_a"] if game["batting_team"] == "A" else game["team_b"]
    bowl_list = game["team_b"] if game["batting_team"] == "A" else game["team_a"]

    bat_id, bat_name = bat_list[game["bat_idx"]]
    bowl_id, bowl_name = bowl_list[game["bowl_idx"]]

    b_num = game["bat_move"]
    bowl_num = game["bowl_move"]
    game["bat_move"] = None
    game["bowl_move"] = None

    await play_shot_animation(
        context,
        group_msg_chat_id,
        group_msg_id,
        bat_name,
        bowl_name,
        b_num,
        game.get("allow_gifs", False),
    )

    eff_wkts = min(game["max_wickets"], len(bat_list))

    if is_reverse_pair_no_ball(b_num, bowl_num, game["no_ball"]):
        game["score"] += 1

        if game["innings"] == 2 and game["score"] >= game["target"]:
            win_team = "Team A" if game["batting_team"] == "A" else "Team B"
            del games[chat_id]
            clear_chat_bowlers(chat_id)
            await context.bot.send_message(
                chat_id=group_msg_chat_id,
                text=(
                    f"**NO BALL! ({b_num}–{bowl_num})** (+1 Extra Run)\n"
                    f"**Team {game['batting_team']} Score:** `{game['score']}/{game['wickets']}` "
                    f"(Balls: `{game['balls_bowled']}/{game['balls_limit']}`)\n\n"
                    f"**{win_team} chased the target and won!**"
                ),
                parse_mode="Markdown"
            )
            return

        game["bowl_idx"] = (game["bowl_idx"] + 1) % len(bowl_list)
        next_bowl_id, next_bowl_name = bowl_list[game["bowl_idx"]]
        tgt = f" | Target: `{game['target']}`" if game["target"] else ""
        dm_ok = await send_dm_bowl_prompt(context, next_bowl_id, bat_name, chat_id, "No-Ball extra delivery!")
        dm_hint = "" if dm_ok else f"\n_{next_bowl_name}, open Bot DM and send /start._"

        await context.bot.send_message(
            chat_id=group_msg_chat_id,
            text=(
                f"**NO BALL! ({b_num} vs {bowl_num})** (+1 Run, No Wicket, Ball Not Counted)\n"
                f"Score: **`{game['score']}/{game['wickets']}`** (All-Out at `{eff_wkts}`) | "
                f"Balls: `{game['balls_bowled']}/{game['balls_limit']}`{tgt}\n"
                f"Batsman (Type `0–6` in Group): **{bat_name}**\n"
                f"Bowler (Type `1–6` in Bot DM): **{next_bowl_name}**{dm_hint}"
            ),
            parse_mode="Markdown"
        )
        return

    game["balls_bowled"] += 1

    if b_num == bowl_num:
        game["wickets"] += 1
        if len(bat_list) > 1:
            game["bat_idx"] = (game["bat_idx"] + 1) % len(bat_list)

        if game["wickets"] >= eff_wkts:
            is_over, msg = end_or_switch_innings(game, "AUTO ALL OUT")
            if is_over:
                del games[chat_id]
                clear_chat_bowlers(chat_id)
                await context.bot.send_message(
                    chat_id=group_msg_chat_id,
                    text=f"**OUT!** (Group Bat `{b_num}` vs DM Bowl `{bowl_num}`)\n\n" + msg,
                    parse_mode="Markdown"
                )
            else:
                nb_list = game["team_a"] if game["batting_team"] == "A" else game["team_b"]
                nbo_list = game["team_b"] if game["batting_team"] == "A" else game["team_a"]
                await send_dm_bowl_prompt(context, nbo_list[0][0], nb_list[0][1], chat_id)
                await context.bot.send_message(
                    chat_id=group_msg_chat_id,
                    text=f"**OUT!** (Group Bat `{b_num}` vs DM Bowl `{bowl_num}`)\n\n" + msg,
                    parse_mode="Markdown"
                )
            return

        if game["balls_bowled"] >= game["balls_limit"]:
            is_over, msg = end_or_switch_innings(game, "BALLS COMPLETED")
            if is_over:
                del games[chat_id]
                clear_chat_bowlers(chat_id)
                await context.bot.send_message(
                    chat_id=group_msg_chat_id,
                    text=f"**OUT!** (Group Bat `{b_num}` vs DM Bowl `{bowl_num}`)\n\n" + msg,
                    parse_mode="Markdown"
                )
            else:
                nb_list = game["team_a"] if game["batting_team"] == "A" else game["team_b"]
                   nbo_list = game["team_b"] if game["batting_team"] == "A" else game["team_a"]
                await send_dm_bowl_prompt(context, nbo_list[0][0], nb_list[0][1], chat_id)
                await context.bot.send_message(
                    chat_id=group_msg_chat_id,
                    text=f"**OUT!** (Group Bat `{b_num}` vs DM Bowl `{bowl_num}`)\n\n" + msg,
                    parse_mode="Markdown"
                )
            return

        next_bat_name = bat_list[game["bat_idx"]][1]
        game["bowl_idx"] = (game["bowl_idx"] + 1) % len(bowl_list)
        next_bowl_id, next_bowl_name = bowl_list[game["bowl_idx"]]
        tgt = f" | Target: `{game['target']}`" if game["target"] else ""
        dm_ok = await send_dm_bowl_prompt(context, next_bowl_id, next_bat_name, chat_id)
        dm_hint = "" if dm_ok else f"\n_{next_bowl_name}, open Bot DM and send /start._"

        await context.bot.send_message(
            chat_id=group_msg_chat_id,
            text=(
                f"**WICKET!** {bat_name} OUT (Group Bat `{b_num}` vs DM Bowl `{bowl_num}`)\n"
                f"Score: **`{game['score']}/{game['wickets']}`** (All-Out at `{eff_wkts}`) | "
                f"Balls: `{game['balls_bowled']}/{game['balls_limit']}`{tgt}\n"
                f"Batsman (Type `0–6` in Group): **{next_bat_name}**\n"
                f"Bowler (Type `1–6` in Bot DM): **{next_bowl_name}**{dm_hint}"
            ),
            parse_mode="Markdown"
        )
    else:
        game["score"] += b_num
        if game["innings"] == 2 and game["score"] >= game["target"]:
            win_team = "Team A" if game["batting_team"] == "A" else "Team B"
            del games[chat_id]
            clear_chat_bowlers(chat_id)
            await context.bot.send_message(
                chat_id=group_msg_chat_id,
                text=(
                    f"Group Bat: `{b_num}` | DM Bowl: `{bowl_num}`\n"
                    f"Score: **`{game['score']}/{game['wickets']}`** | "
                    f"Balls: `{game['balls_bowled']}/{game['balls_limit']}` (Target chased!)\n"
                    f"**{win_team} won the match!**"
                ),
                parse_mode="Markdown"
            )
            return

        if game["balls_bowled"] >= game["balls_limit"]:
            is_over, msg = end_or_switch_innings(game, "BALLS COMPLETED")
            if is_over:
                del games[chat_id]
                clear_chat_bowlers(chat_id)
                await context.bot.send_message(
                    chat_id=group_msg_chat_id,
                    text=f"Group Bat: `{b_num}` | DM Bowl: `{bowl_num}`\n\n" + msg,
                    parse_mode="Markdown"
                )
            else:
                nb_list = game["team_a"] if game["batting_team"] == "A" else game["team_b"]
                nbo_list = game["team_b"] if game["batting_team"] == "A" else game["team_a"]
                await send_dm_bowl_prompt(context, nbo_list[0][0], nb_list[0][1], chat_id)
                await context.bot.send_message(
                    chat_id=group_msg_chat_id,
                    text=f"Group Bat: `{b_num}` | DM Bowl: `{bowl_num}`\n\n" + msg,
                    parse_mode="Markdown"
                )
            return

        game["bowl_idx"] = (game["bowl_idx"] + 1) % len(bowl_list)
        next_bowl_id, next_bowl_name = bowl_list[game["bowl_idx"]]
        tgt = f" | Target: `{game['target']}`" if game["target"] else ""
        dm_ok = await send_dm_bowl_prompt(context, next_bowl_id, bat_name, chat_id)
        dm_hint = "" if dm_ok else f"\n_{next_bowl_name}, open Bot DM and send /start._"

        await context.bot.send_message(
            chat_id=group_msg_chat_id,
            text=(
                f"Group Bat: `{b_num}` | DM Bowl: `{bowl_num}`\n"
                f"Score: **`{game['score']}/{game['wickets']}`** (All-Out at `{eff_wkts}`) | "
                f"Balls: `{game['balls_bowled']}/{game['balls_limit']}`{tgt}\n"
                f"Batsman (Type `0–6` in Group): **{bat_name}**\n"
                f"Bowler (Type `1–6` in Bot DM): **{next_bowl_name}**{dm_hint}"
            ),
            parse_mode="Markdown"
        )

async def group_typed_bat_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type not in ("group", "supergroup"):
        return
    if not update.message or not update.message.text:
        return

    chat_id = update.effective_chat.id
    game = games.get(chat_id)
    if not game or game.get("mode") != "playing_team":
        return

    bat_list = game["team_a"] if game["batting_team"] == "A" else game["team_b"]
    bowl_list = game["team_b"] if game["batting_team"] == "A" else game["team_a"]
    bat_id, bat_name = bat_list[game["bat_idx"]]
    _, bowl_name = bowl_list[game["bowl_idx"]]

    if update.effective_user.id != bat_id:
        return

    raw = update.message.text.strip()
    if not raw.isdigit():
        return

    num = int(raw)
    if num < 0 or num > 6:
        await update.message.reply_text("Batsman must type a number from `0` to `6`.", parse_mode="Markdown")
        return

    game["bat_move"] = num
    if "group_msg" not in game:
        status_msg = await update.message.reply_text(
            f"Bat `{num}` locked by **{bat_name}**. Waiting for **{bowl_name}** to type `1–6` in Bot DM.",
            parse_mode="Markdown"
        )
        game["group_msg"] = (status_msg.chat_id, status_msg.message_id)
    else:
        await update.message.reply_text(
            f"Bat `{num}` locked by **{bat_name}**. Waiting for **{bowl_name}** in Bot DM.",
            parse_mode="Markdown"
        )

    if game.get("bowl_move") is not None:
        g_cid, g_mid = game["group_msg"]
        await resolve_team_delivery(context, chat_id, g_cid, g_mid, game)

async def dm_typed_bowl_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != "private":
        return
    if not update.message or not update.message.text:
        return

    user = update.effective_user
    chat_id = dm_bowlers.get(user.id)
    if not chat_id or chat_id not in games:
        return

    game = games[chat_id]
    if game.get("mode") != "playing_team":
        return

    bowl_list = game["team_b"] if game["batting_team"] == "A" else game["team_a"]
    bowl_id, _ = bowl_list[game["bowl_idx"]]
    if user.id != bowl_id:
        await update.message.reply_text("It is not your bowling turn right now.")
        return

    raw = update.message.text.strip()
    if not raw.isdigit():
        await update.message.reply_text("Please type a number from `1` to `6`.", parse_mode="Markdown")
        return

    num = int(raw)
    if num < 1 or num > 6:
        await update.message.reply_text("Bowling number must be between `1` and `6`. Try again:", parse_mode="Markdown")
        return

    game["bowl_move"] = num
    await update.message.reply_text(f"Bowl `{num}` locked. Check the group for the animation and result.")

    if game.get("bat_move") is not None and "group_msg" in game:
        g_cid, g_mid = game["group_msg"]
        await resolve_team_delivery(context, chat_id, g_cid, g_mid, game)

async def callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user = query.from_user
    data = query.data

    chat_id = query.message.chat_id
    if chat_id not in games:

      chat_id = query.message.chat_id
    if chat_id not in games:
        return
    game = games[chat_id]

    if game["mode"] == "team_setup":
        if data == "join_a":
            game["team_b"].pop(user.id, None)
            game["team_a"][user.id] = user.first_name
            await query.edit_message_text(format_team_setup(game), reply_markup=team_setup_kb(game), parse_mode="Markdown")

        elif data == "join_b":
            game["team_a"].pop(user.id, None)
            game["team_b"][user.id] = user.first_name
            await query.edit_message_text(format_team_setup(game), reply_markup=team_setup_kb(game), parse_mode="Markdown")

        elif data == "toggle_nb":
            if user.id != game["host"]:
                await query.answer("Only the host can change No-Ball.", show_alert=True)
                return
            game["no_ball"] = not game["no_ball"]
            await query.edit_message_text(format_team_setup(game), reply_markup=team_setup_kb(game), parse_mode="Markdown")

        elif data == "toggle_gifs":
            if user.id != game["host"]:
                await query.answer("Only the host can change Group GIFs permission.", show_alert=True)
                return
            game["allow_gifs"] = not game["allow_gifs"]
            await query.edit_message_text(format_team_setup(game), reply_markup=team_setup_kb(game), parse_mode="Markdown")

        elif data == "menu_balls":
            if user.id != game["host"]:
                await query.answer("Only the host can change balls limit.", show_alert=True)
                return
            await query.edit_message_text(
                f"**Select Balls Limit per Innings** (Current: `{game['balls_limit']}`):",
                reply_markup=balls_picker_kb(),
                parse_mode="Markdown"
            )

        elif data == "menu_wkts":
            if user.id != game["host"]:
                await query.answer("Only the host can change wickets limit.", show_alert=True)
                return
            await query.edit_message_text(
                f"**Select Max Wickets per Innings** (Current: `{game['max_wickets']}` — Auto All-Out):",
                reply_markup=wickets_picker_kb(),
                parse_mode="Markdown"
            )

        elif data.startswith("set_balls_"):
            game["balls_limit"] = int(data.split("_")[2])
            await query.edit_message_text(format_team_setup(game), reply_markup=team_setup_kb(game), parse_mode="Markdown")

        elif data.startswith("set_wkt_"):
            game["max_wickets"] = int(data.split("_")[2])
            await query.edit_message_text(format_team_setup(game), reply_markup=team_setup_kb(game), parse_mode="Markdown")

        elif data == "back_setup":
            await query.edit_message_text(format_team_setup(game), reply_markup=team_setup_kb(game), parse_mode="Markdown")

        elif data == "start_team":
            if user.id != game["host"]:
                await query.answer("Only the host can start the match.", show_alert=True)
                return
            if len(game["team_a"]) < 1 or len(game["team_b"]) < 1:
                await query.answer("At least 1 player is required in Team A and Team B.", show_alert=True)
                return

            a_list = list(game["team_a"].items())
            b_list = list(game["team_b"].items())
            eff_wkts = min(game["max_wickets"], len(a_list))

            games[chat_id] = {
                "mode": "playing_team",
                "host": game["host"],
                "team_a": a_list,
                "team_b": b_list,
                "balls_limit": game["balls_limit"],
                "max_wickets": game["max_wickets"],
                "no_ball": game["no_ball"],
                "allow_gifs": game["allow_gifs"],
                "batting_team": "A",
                "bat_idx": 0,
                "bowl_idx": 0,
                "score": 0,
                "wickets": 0,
                "balls_bowled": 0,
                "innings": 1,
                "target": None,
                "bat_move": None,
                "bowl_move": None,
                "group_msg": (query.message.chat_id, query.message.message_id)
            }
            g = games[chat_id]
            bat_name = a_list[0][1]
            bowl_id, bowl_name = b_list[0]
            nb_txt = "ON (1-6 & 6-1)" if g["no_ball"] else "OFF"
            gif_txt = "ON" if g["allow_gifs"] else "OFF"

            dm_ok = await send_dm_bowl_prompt(context, bowl_id, bat_name, chat_id)
            dm_hint = "" if dm_ok else f"\n_{bowl_name}, open Bot DM and send /start._"

            await query.edit_message_text(
                f"**Team Match Started!** (Team A: {len(a_list)} vs Team B: {len(b_list)})\n"
                f"Balls: `{g['balls_limit']}` | Max Wkts: `{g['max_wickets']}` (All-Out at `{eff_wkts}`) | "
                f"No-Ball: `{nb_txt}` | GIFs: `{gif_txt}`\n\n"
                f"**Innings 1 — Team A Batting**\n"
                f"Batsman (Type `0–6` in Group): **{bat_name}**\n"
                f"Bowler (Type `1–6` in Bot DM): **{bowl_name}**{dm_hint}",
                parse_mode="Markdown"
            )

    elif game["mode"] == "solo_lobby":
        if data == "join_solo_pool":
            game["players"][user.id] = user.first_name
            await query.edit_message_text(
                format_solo_lobby(game),
                reply_markup=solo_lobby_kb(game),
                parse_mode="Markdown"
            )
        elif data in ("start_solo_1v1", "start_solo_all"):
            if user.id != game["host"]:
                await query.answer("Only the host can start the match.", show_alert=True)
                return
            if len(game["players"]) < 2:
                await query.answer("At least 2 players must join first.", show_alert=True)
                return
            mode_label = "1v1" if data == "start_solo_1v1" else "Solo All"
            del games[chat_id]
            clear_chat_bowlers(chat_id)
            await query.edit_message_text(
                f"**{mode_label} Lobby Started by Host!** Players: {', '.join(game['players'].values())}."
            )

def main():
    token = os.environ.get("BOT_TOKEN")
    if not token:
        raise RuntimeError("Missing BOT_TOKEN environment variable.")

    threading.Thread(target=start_health_server, daemon=True).start()

  app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("rules", rules_cmd))
    app.add_handler(CommandHandler("cancel", cancel_cmd))
    app.add_handler(CommandHandler("setgif", setgif_cmd))
    app.add_handler(CommandHandler("gifs", gifs_status_cmd))
    app.add_handler(CommandHandler("team_match", team_match_cmd))
    app.add_handler(CommandHandler("solo", solo_cmd))
    app.add_handler(CallbackQueryHandler(callbacks))
    app.add_handler(MessageHandler(filters.ANIMATION, gif_upload_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE, dm_typed_bowl_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & (filters.ChatType.GROUP | filters.ChatType.SUPERGROUP), group_typed_bat_handler))
    print("Cricket Bot is live...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
  
              
