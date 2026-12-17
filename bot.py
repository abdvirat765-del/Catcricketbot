import asyncio
import os
import threading
from flask import Flask
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, ContextTypes

# --- Health Server (for Render Web Service port binding) ---
web_app = Flask(__name__)

@web_app.route("/")
def health_check():
    return "Cricket Bot is alive and running 24/7!", 200

def start_health_server():
    port = int(os.environ.get("PORT", "10000"))
    web_app.run(host="0.0.0.0", port=port, use_reloader=False)

# --- Game State ---
games = {}          # chat_id -> game state
dm_bowlers = {}     # bowler_user_id -> active group chat_id

OVER_OPTIONS = [1, 2, 3, 4, 5, 6, 7, 8, 10, 15, 20]
WICKET_OPTIONS = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]

# Distinct multi-step animation frames for each batsman shot (0 through 6)
SHOT_ANIMATIONS = {
    0: [
        "🎯 Bowler runs in... `•──────🏏`",
        "🛡️ Batsman blocks solidly... `•───🏏──`",
        "🧱 **DOT BALL (0)!** Clean defense, no run."
    ],
    1: [
        "🎯 Bowler delivers... `•──────🏏`",
        "👟 Batsman taps & calls quick single... `•─🏏────`",
        "🏃 **SINGLE (1)!** Easy run taken."
    ],
    2: [
        "🎯 Bowler steams in... `•──────🏏`",
        "⚡ Batsman punches into the gap & pushes hard... `•🏏─────`",
        "🏃‍♂️🏃‍♂️ **TWO RUNS (2)!** Sharp running between wickets."
    ],
    3: [
        "🎯 Bowler fires it in... `•──────🏏`",
        "🌊 Batsman slices past slips into deep outfield... `🏏──────`",
        "🔥 **THREE RUNS (3)!** Great placement & hustle."
    ],
    4: [
        "🎯 Bowler pitches it up... `•──────🏏`",
        "🏏 **CRACK!** Sweet timing through the covers... `💥───────`",
        " boundary **FOUR (4)!** Races away to the boundary rope!"
    ],
    5: [
        "🎯 Bowler bowls hard... `•──────🏏`",
        "🎯 Fielder misses & shy at stumps goes wild... `🎯💨───🏏`",
        "🚨 **FIVE RUNS (5)!** Wild overthrow chaos!"
    ],
    6: [
        "🎯 Bowler loads up a bouncer/slot ball... `•──────🏏`",
        "🚀 **MASSIVE SWING!** High into the night sky... `🌌✨────`",
        "🎆 **SIXER (6)!** Out of the park! Huge maximum!"
    ],
}

def group_bat_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(str(i), callback_data=f"gbat_{i}") for i in range(0, 4)],
        [InlineKeyboardButton(str(i), callback_data=f"gbat_{i}") for i in range(4, 7)]
    ])

def format_overs_balls(overs: int, balls: int) -> str:
    return f"{overs}.{balls}"

def is_reverse_pair_no_ball(b_num: int, bowl_num: int, no_ball_on: bool) -> bool:
    if not no_ball_on:
        return False
    return (b_num == 1 and bowl_num == 6) or (b_num == 6 and bowl_num == 1)

def team_setup_kb(game: dict) -> InlineKeyboardMarkup:
    nb_label = "No-Ball (1-6 / 6-1): ON ✅" if game["no_ball"] else "No-Ball (1-6 / 6-1): OFF ❌"
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"Join Team A ({len(game['team_a'])})", callback_data="join_a"),
            InlineKeyboardButton(f"Join Team B ({len(game['team_b'])})", callback_data="join_b"),
        ],
        [
            InlineKeyboardButton(f"Overs: {game['overs_limit']} ▾", callback_data="menu_overs"),
            InlineKeyboardButton(f"Wickets: {game['max_wickets']} ▾", callback_data="menu_wkts"),
        ],
        [InlineKeyboardButton(nb_label, callback_data="toggle_nb")],
        [InlineKeyboardButton("▶️ Start Team Match", callback_data="start_team")]
    ])

def overs_picker_kb() -> InlineKeyboardMarkup:
    rows = []
    for i in range(0, len(OVER_OPTIONS), 4):
        chunk = OVER_OPTIONS[i:i + 4]
        rows.append([InlineKeyboardButton(f"{o} Ov", callback_data=f"set_ov_{o}") for o in chunk])
    rows.append([InlineKeyboardButton("⬅️ Back to Match Setup", callback_data="back_setup")])
    return InlineKeyboardMarkup(rows)

def wickets_picker_kb() -> InlineKeyboardMarkup:
    rows = []
    for i in range(0, len(WICKET_OPTIONS), 5):
        chunk = WICKET_OPTIONS[i:i + 5]
        rows.append([InlineKeyboardButton(f"{w} Wkt", callback_data=f"set_wkt_{w}") for w in chunk])
    rows.append([InlineKeyboardButton("⬅️ Back to Match Setup", callback_data="back_setup")])
    return InlineKeyboardMarkup(rows)

def format_team_setup(game: dict) -> str:
    a_names = ", ".join(game["team_a"].values()) or "_None yet_"
    b_names = ", ".join(game["team_b"].values()) or "_None yet_"
    nb_status = "ON (1-6 & 6-1 = No-Ball)" if game["no_ball"] else "OFF"
    return (
        f"🏟️ **Team vs Team Match Setup**\n"
        f"• **Overs:** `{game['overs_limit']}` | **Wickets:** `{game['max_wickets']}` (Auto All-Out)\n"
        f"• **No-Ball (Team Only):** `{nb_status}` | **Uneven Teams:** Allowed\n"
        f"• **Controls:** Batsman taps `0–6` in **Group**, Bowler **types** `1–6` in **Bot DM**\n\n"
        f"**Team A ({len(game['team_a'])}):** {a_names}\n"
        f"**Team B ({len(game['team_b'])}):** {b_names}"
    )

def solo_lobby_kb(game: dict) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"➕ Join ({len(game['players'])})", callback_data="join_solo_pool")],
        [
            InlineKeyboardButton("⚔️ Start 1v1", callback_data="start_solo_1v1"),
            InlineKeyboardButton("🔥 Start Solo All", callback_data="start_solo_all"),
        ]
    ])

def format_solo_lobby(game: dict) -> str:
    names = ", ".join(game["players"].values())
    return (
        f"🏏 **Open Solo / 1v1 Lobby**\n"
        f"Entha mandina join avvacchu! (Batsman in Group, Bowler types in Bot DM)\n\n"
        f"**Joined ({len(game['players'])}):** {names}"
    )

async def send_dm_bowl_prompt(context: ContextTypes.DEFAULT_TYPE, bowler_id: int, bowler_name: str, batter_name: str, chat_id: int, note: str = ""):
    dm_bowlers[bowler_id] = chat_id
    msg = (
        f"🎯 **Your Turn to Bowl!** (Batter: **{batter_name}**)\n"
        f"{note + chr(10) if note else ''}"
        f"Button ledu — direct ga **type chesi** `1` nunchi `6` varaku number send chey:"
    )
    try:
        await context.bot.send_message(
            chat_id=bowler_id,
            text=msg,
            parse_mode="Markdown"
        )
        return True
    except Exception:
        return False

def clear_chat_bowlers(chat_id: int):
    to_remove = [uid for uid, cid in dm_bowlers.items() if cid == chat_id]
    for uid in to_remove:
        dm_bowlers.pop(uid, None)

async def play_shot_animation(context: ContextTypes.DEFAULT_TYPE, chat_id: int, msg_id: int, bat_name: str, bowl_name: str, b_num: int):
    frames = SHOT_ANIMATIONS.get(b_num, SHOT_ANIMATIONS[1])
    for idx, frame in enumerate(frames):
        header = f"🏏 **{bat_name}** vs 🎯 **{bowl_name}**\n"
        footer = "\n_Evaluating delivery..._" if idx < len(frames) - 1 else ""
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

# --- Commands ---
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
                    f"🎯 **DM Connected!** Batter: **{bat_name}**\n"
                    f"Direct ga **type chesi** `1`–`6` number pampu:",
                    parse_mode="Markdown"
                )
                return

    await update.message.reply_text(
        "🏏 **Cricket Bot Online (24/7)!**\n\n"
        "• `/team_match` — Team vs Team (Uneven OK, Overs `1–20`, Manual Wickets + Auto All-Out, No-Ball `1-6 / 6-1`)\n"
        "• `/solo` — Open Solo / 1v1 Lobby\n"
        "• `/rules` — Match rules\n"
        "• `/cancel` — Cancel match/lobby",
        parse_mode="Markdown"
    )

async def rules_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "📜 **Match Rules**\n\n"
        "• **Group + DM Typed Bowl:** Batsman **Group** lo `0–6` button nokkutadu; Bowler **Bot DM** lo `1–6` **type chesi** send chestadu.\n"
        "• **Shot Animations:** Prathi `0–6` number ki separate delivery animation play avutundi.\n"
        "• **No-Ball (Team Match Only):** `ON` unte `1–6` or `6–1` padithe **NO BALL** (`+1` run, no wicket, ball not counted).\n"
        "• **Auto All-Out:** `min(max_wickets, batting_team_size)` wickets padagane automatic all-out.\n"
        "• **Uneven Teams:** Team sizes equal avvalsina avasaram ledu.",
        parse_mode="Markdown"
    )

async def cancel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id in games:
        del games[chat_id]
        clear_chat_bowlers(chat_id)
        await update.message.reply_text("🛑 Match / lobby cancelled.")
    else:
        await update.message.reply_text("ℹ️ Active match/lobby emi ledu.")

async def team_match_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user = update.effective_user
    clear_chat_bowlers(chat_id)
    games[chat_id] = {
        "mode": "team_setup",
        "host": user.id,
        "team_a": {user.id: user.first_name},
        "team_b": {},
        "overs_limit": 2,
        "max_wickets": 2,
        "no_ball": False,
    }
    await update.message.reply_text(
        format_team_setup(games[chat_id]),
        reply_markup=team_setup_kb(games[chat_id]),
        parse_mode="Markdown"
    )

async def solo_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user = update.effective_user
    clear_chat_bowlers(chat_id)
    games[chat_id] = {
        "mode": "solo_lobby",
        "host": user.id,
        "players": {user.id: user.first_name},
        "no_ball": False,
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
        game["overs"] = 0
        game["balls"] = 0
        game["bat_move"] = None
        game["bowl_move"] = None

        next_bat_list = game["team_a"] if game["batting_team"] == "A" else game["team_b"]
        next_bowl_list = game["team_b"] if game["batting_team"] == "A" else game["team_a"]
        next_bat = next_bat_list[0][1]
        next_bowl = next_bowl_list[0][1]
        eff_wkts = min(game["max_wickets"], len(next_bat_list))

        text = (
            f"🔔 **INNINGS 1 OVER — {reason}!**\n"
            f"🎯 **Target for Team {game['batting_team']}:** `{game['target']}` runs "
            f"(in `{game['overs_limit']}` overs, `{eff_wkts}` wkts)\n\n"
            f"🔄 **Innings 2: Team {game['batting_team']} Batting**\n"
            f"🏏 Batsman (Group): **{next_bat}** | 🎯 Bowler (Type in DM): **{next_bowl}**\n"
            f"Batsman group lo `0–6` select cheyandi:"
        )
        return False, text

    defending_team = "Team B" if cur_batting == "A" else "Team A"
    text = (
        f"🏁 **MATCH OVER — {reason}!**\n"
        f"Target `{game['target']}` not chased.\n"
        f"🏆 **{defending_team}** won the match!"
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

    # Play unique animation for batsman's 0-6 number
    await play_shot_animation(context, group_msg_chat_id, group_msg_id, bat_name, bowl_name, b_num)

    eff_wkts = min(game["max_wickets"], len(bat_list))

    # Check 1-6 or 6-1 No-Ball (only when No-Ball ON in team mode)
    if is_reverse_pair_no_ball(b_num, bowl_num, game["no_ball"]):
        game["score"] += 1
        ov_str = format_overs_balls(game["overs"], game["balls"])

        if game["innings"] == 2 and game["score"] >= game["target"]:
            win_team = "Team A" if game["batting_team"] == "A" else "Team B"
            del games[chat_id]
            clear_chat_bowlers(chat_id)
            await context.bot.edit_message_text(
                chat_id=group_msg_chat_id,
                message_id=group_msg_id,
                text=(
                    f"🚨 **NO BALL! ({b_num}–{bowl_num})** (+1 Extra Run)\n"
                    f"**Team {game['batting_team']} Score:** `{game['score']}/{game['wickets']}` (`{ov_str}/{game['overs_limit']}` ov)\n\n"
                    f"🏆 **{win_team}** chased the target and won!"
                ),
                parse_mode="Markdown"
            )
            return

        game["bowl_idx"] = (game["bowl_idx"] + 1) % len(bowl_list)
        next_bowl_id, next_bowl_name = bowl_list[game["bowl_idx"]]
        tgt = f" | Target: `{game['target']}`" if game["target"] else ""
        dm_ok = await send_dm_bowl_prompt(context, next_bowl_id, next_bowl_name, bat_name, chat_id, "🚨 No-Ball extra delivery!")
        dm_hint = "" if dm_ok else f"\n⚠️ _{next_bowl_name}, Bot DM open chesi /start kottu._"

        await context.bot.edit_message_text(
            chat_id=group_msg_chat_id,
            message_id=group_msg_id,
            text=(
                f"🚨 **NO BALL! ({b_num} vs {bowl_num})** (+1 Run, Wicket Safe, Ball Not Counted)\n"
                f"Score: **`{game['score']}/{game['wickets']}`** (Max `{eff_wkts}`) | Overs: `{ov_str}/{game['overs_limit']}`{tgt}\n"
                f"🏏 Batsman (Group): **{bat_name}** | 🎯 Next Bowler (DM Type): **{next_bowl_name}**{dm_hint}\n"
                f"Batsman group lo `0–6` select cheyandi:"
            ),
            reply_markup=group_bat_kb(),
            parse_mode="Markdown"
        )
        return

    # Valid ball: advance overs/balls
    game["balls"] += 1
    if game["balls"] >= 6:
        game["overs"] += 1
        game["balls"] = 0

    ov_str = format_overs_balls(game["overs"], game["balls"])

    if b_num == bowl_num:
        game["wickets"] += 1
        if len(bat_list) > 1:
            game["bat_idx"] = (game["bat_idx"] + 1) % len(bat_list)

        if game["wickets"] >= eff_wkts:
            is_over, msg = end_or_switch_innings(game, "AUTO ALL OUT")
            if is_over:
                del games[chat_id]
                clear_chat_bowlers(chat_id)
                await context.bot.edit_message_text(
                    chat_id=group_msg_chat_id,
                    message_id=group_msg_id,
                    text=f"☝️ **OUT!** (Group Bat `{b_num}` vs DM Typed Bowl `{bowl_num}`)\n\n" + msg,
                    parse_mode="Markdown"
                )
            else:
                nb_list = game["team_a"] if game["batting_team"] == "A" else game["team_b"]
                nbo_list = game["team_b"] if game["batting_team"] == "A" else game["team_a"]
                await send_dm_bowl_prompt(context, nbo_list[0][0], nbo_list[0][1], nb_list[0][1], chat_id)
                await context.bot.edit_message_text(
                    chat_id=group_msg_chat_id,
                    message_id=group_msg_id,
                    text=f"☝️ **OUT!** (Group Bat `{b_num}` vs DM Typed Bowl `{bowl_num}`)\n\n" + msg,
                    reply_markup=group_bat_kb(),
                    parse_mode="Markdown"
                )
            return

        if game["overs"] >= game["overs_limit"]:
            is_over, msg = end_or_switch_innings(game, "OVERS COMPLETED")
            if is_over:
                del games[chat_id]
                clear_chat_bowlers(chat_id)
                await context.bot.edit_message_text(
                    chat_id=group_msg_chat_id,
                    message_id=group_msg_id,
                    text=f"☝️ **OUT!** (Group Bat `{b_num}` vs DM Typed Bowl `{bowl_num}`)\n\n" + msg,
                    parse_mode="Markdown"
                )
            else:
                nb_list = game["team_a"] if game["batting_team"] == "A" else game["team_b"]
                nbo_list = game["team_b"] if game["batting_team"] == "A" else game["team_a"]
                await send_dm_bowl_prompt(context, nbo_list[0][0], nbo_list[0][1], nb_list[0][1], chat_id)
                await context.bot.edit_message_text(
                    chat_id=group_msg_chat_id,
                    message_id=group_msg_id,
                    text=f"☝️ **OUT!** (Group Bat `{b_num}` vs DM Typed Bowl `{bowl_num}`)\n\n" + msg,
                    reply_markup=group_bat_kb(),
                    parse_mode="Markdown"
                )
            return

        next_bat_name = bat_list[game["bat_idx"]][1]
        game["bowl_idx"] = (game["bowl_idx"] + 1) % len(bowl_list)
        next_bowl_id, next_bowl_name = bowl_list[game["bowl_idx"]]
        tgt = f" | Target: `{game['target']}`" if game["target"] else ""
        dm_ok = await send_dm_bowl_prompt(context, next_bowl_id, next_bowl_name, next_bat_name, chat_id)
        dm_hint = "" if dm_ok else f"\n⚠️ _{next_bowl_name}, Bot DM open chesi /start kottu._"

        await context.bot.edit_message_text(
            chat_id=group_msg_chat_id,
            message_id=group_msg_id,
            text=(
                f"☝️ **WICKET!** {bat_name} OUT (Group Bat `{b_num}` vs DM Typed Bowl `{bowl_num}`)\n"
                f"Score: **`{game['score']}/{game['wickets']}`** (All-Out at `{eff_wkts}`) | Overs: `{ov_str}/{game['overs_limit']}`{tgt}\n"
                f"🏏 Next Batsman (Group): **{next_bat_name}** | 🎯 Bowler (DM Type): **{next_bowl_name}**{dm_hint}\n"
                f"Batsman group lo `0–6` select cheyandi:"
            ),
            reply_markup=group_bat_kb(),
            parse_mode="Markdown"
        )
    else:
        game["score"] += b_num
        if game["innings"] == 2 and game["score"] >= game["target"]:
            win_team = "Team A" if game["batting_team"] == "A" else "Team B"
            del games[chat_id]
            clear_chat_bowlers(chat_id)
            await context.bot.edit_message_text(
                chat_id=group_msg_chat_id,
                message_id=group_msg_id,
                text=(
                    f"🏏 Group Bat: `{b_num}` | 🎯 DM Typed Bowl: `{bowl_num}`\n"
                    f"Score: **`{game['score']}/{game['wickets']}`** | Overs: `{ov_str}/{game['overs_limit']}` (Target chased!)\n"
                    f"🏆 **{win_team}** won the match!"
                ),
                parse_mode="Markdown"
            )
            return

        if game["overs"] >= game["overs_limit"]:
            is_over, msg = end_or_switch_innings(game, "OVERS COMPLETED")
            if is_over:
                del games[chat_id]
                clear_chat_bowlers(chat_id)
                await context.bot.edit_message_text(
                    chat_id=group_msg_chat_id,
                    message_id=group_msg_id,
                    text=f"🏏 Group Bat: `{b_num}` | 🎯 DM Typed Bowl: `{bowl_num}`\n\n" + msg,
                    parse_mode="Markdown"
                )
            else:
                nb_list = game["team_a"] if game["batting_team"] == "A" else game["team_b"]
                nbo_list = game["team_b"] if game["batting_team"] == "A" else game["team_a"]
                await send_dm_bowl_prompt(context, nbo_list[0][0], nbo_list[0][1], nb_list[0][1], chat_id)
                await context.bot.edit_message_text(
                    chat_id=group_msg_chat_id,
                    message_id=group_msg_id,
                    text=f"🏏 Group Bat: `{b_num}` | 🎯 DM Typed Bowl: `{bowl_num}`\n\n" + msg,
                    reply_markup=group_bat_kb(),
                    parse_mode="Markdown"
                )
            return

        game["bowl_idx"] = (game["bowl_idx"] + 1) % len(bowl_list)
        next_bowl_id, next_bowl_name = bowl_list[game["bowl_idx"]]
        tgt = f" | Target: `{game['target']}`" if game["target"] else ""
        dm_ok = await send_dm_bowl_prompt(context, next_bowl_id, next_bowl_name, bat_name, chat_id)
        dm_hint = "" if dm_ok else f"\n⚠️ _{next_bowl_name}, Bot DM open chesi /start kottu._"

        await context.bot.edit_message_text(
            chat_id=group_msg_chat_id,
            message_id=group_msg_id,
            text=(
                f"🏏 Group Bat: `{b_num}` | 🎯 DM Typed Bowl: `{bowl_num}`\n"
                f"Score: **`{game['score']}/{game['wickets']}`** (All-Out at `{eff_wkts}`) | Overs: `{ov_str}/{game['overs_limit']}`{tgt}\n"
                f"🏏 Batsman (Group): **{bat_name}** | 🎯 Next Bowler (DM Type): **{next_bowl_name}**{dm_hint}\n"
                f"Batsman group lo `0–6` select cheyandi:"
            ),
            reply_markup=group_bat_kb(),
            parse_mode="Markdown"
        )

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
        await update.message.reply_text("ℹ️ Ippudu mee bowling turn kadu.")
        return

    raw_text = update.message.text.strip()
    if not raw_text.isdigit():
        await update.message.reply_text("⚠️ Dayachesi `1` nunchi `6` varaku oka number type chesi send chey.")
        return

    num = int(raw_text)
    if num < 1 or num > 6:
        await update.message.reply_text("⚠️ Bowl number `1` to `6` madhyalo undali. Malli type chey:")
        return

    game["bowl_move"] = num
    await update.message.reply_text(f"✅ Typed bowl `{num}` locked! Group lo animation & result chudandi.")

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
            game["no_ball"] = not game["no_ball"]
            await query.edit_message_text(format_team_setup(game), reply_markup=team_setup_kb(game), parse_mode="Markdown")

        elif data == "menu_overs":
            await query.edit_message_text(
                f"⏱️ **Select Overs per Innings** (Current: `{game['overs_limit']}`):",
                reply_markup=overs_picker_kb(),
                parse_mode="Markdown"
            )

        elif data == "menu_wkts":
            await query.edit_message_text(
                f"☝️ **Select Max Wickets per Innings** (Current: `{game['max_wickets']}` — Auto All-Out):",
                reply_markup=wickets_picker_kb(),
                parse_mode="Markdown"
            )

        elif data.startswith("set_ov_"):
            game["overs_limit"] = int(data.split("_")[2])
            await query.edit_message_text(format_team_setup(game), reply_markup=team_setup_kb(game), parse_mode="Markdown")

        elif data.startswith("set_wkt_"):
            game["max_wickets"] = int(data.split("_")[2])
            await query.edit_message_text(format_team_setup(game), reply_markup=team_setup_kb(game), parse_mode="Markdown")

        elif data == "back_setup":
            await query.edit_message_text(format_team_setup(game), reply_markup=team_setup_kb(game), parse_mode="Markdown")

        elif data == "start_team":
            if len(game["team_a"]) < 1 or len(game["team_b"]) < 1:
                await query.answer("Team A and Team B lo kaneesam okkokkaru undali!", show_alert=True)
                return

            a_list = list(game["team_a"].items())
            b_list = list(game["team_b"].items())
            eff_wkts = min(game["max_wickets"], len(a_list))

            games[chat_id] = {
                "mode": "playing_team",
                "team_a": a_list,
                "team_b": b_list,
                "overs_limit": game["overs_limit"],
                "max_wickets": game["max_wickets"],
                "no_ball": game["no_ball"],
                "batting_team": "A",
                "bat_idx": 0,
                "bowl_idx": 0,
                "score": 0,
                "wickets": 0,
                "overs": 0,
                "balls": 0,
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

            dm_ok = await send_dm_bowl_prompt(context, bowl_id, bowl_name, bat_name, chat_id)
            dm_hint = "" if dm_ok else f"\n⚠️ _{bowl_name}, Bot DM open chesi /start kottu._"

            await query.edit_message_text(
                f"🏟️ **Team Match Started!** (A: {len(a_list)} vs B: {len(b_list)})\n"
                f"Overs: `{g['overs_limit']}` | Max Wkts: `{g['max_wickets']}` (All-Out at `{eff_wkts}`) | No-Ball: `{nb_txt}`\n\n"
                f"**Innings 1 — Team A Batting**\n"
                f"🏏 Batsman (Group): **{bat_name}** | 🎯 Bowler (DM Type): **{bowl_name}**{dm_hint}\n"
                f"Batsman group lo `0–6` select cheyandi:",
                reply_markup=group_bat_kb(),
                parse_mode="Markdown"
            )

    elif game["mode"] == "playing_team" and data.startswith("gbat_"):
        num = int(data.split("_")[1])
        bat_list = game["team_a"] if game["batting_team"] == "A" else game["team_b"]
        bowl_list = game["team_b"] if game["batting_team"] == "A" else game["team_a"]

        bat_id, bat_name = bat_list[game["bat_idx"]]
        _, bowl_name = bowl_list[game["bowl_idx"]]

        if user.id != bat_id:
            await query.answer(f"Ippudu {bat_name} batting turn! Mee turn kadu.", show_alert=True)
            return

        game["bat_move"] = num
        game["group_msg"] = (query.message.chat_id, query.message.message_id)

        if game.get("bowl_move") is None:
            await query.answer(f"Bat `{num}` locked! Bowler ({bowl_name}) Bot DM lo type cheyali.")
            return

        await resolve_team_delivery(context, chat_id, query.message.chat_id, query.message.message_id, game)

    elif game["mode"] == "solo_lobby":
        if data == "join_solo_pool":
            game["players"][user.id] = user.first_name
            await query.edit_message_text(
                format_solo_lobby(game),
                reply_markup=solo_lobby_kb(game),
                parse_mode="Markdown"
            )
        elif data in ("start_solo_1v1", "start_solo_all"):
            if len(game["players"]) < 2:
                await query.answer("Kaneesam 2 players join avvali!", show_alert=True)
                return
            await query.edit_message_text(
                f"✅ Solo mode ready with `{len(game['players'])}` players! "
                f"({', '.join(game['players'].values())})"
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
    app.add_handler(CommandHandler("team_match", team_match_cmd))
    app.add_handler(CommandHandler("solo", solo_cmd))
    app.add_handler(CallbackQueryHandler(callbacks))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE, dm_typed_bowl_handler))
    print("Cricket Bot is live...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()

