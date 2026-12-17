import os
import random
import threading
from flask import Flask
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes

# --- Health Server (for Render Web Service port binding) ---
web_app = Flask(__name__)

@web_app.route("/")
def health_check():
    return "Cricket Bot is alive and running 24/7!", 200

def start_health_server():
    port = int(os.environ.get("PORT", "10000"))
    web_app.run(host="0.0.0.0", port=port, use_reloader=False)

# --- Game State ---
games = {}

OVER_OPTIONS = [1, 2, 3, 4, 5, 6, 7, 8, 10, 15, 20]
WICKET_OPTIONS = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]

def number_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(str(i), callback_data=f"ball_{i}") for i in range(1, 4)],
        [InlineKeyboardButton(str(i), callback_data=f"ball_{i}") for i in range(4, 7)]
    ])

def format_overs_balls(overs: int, balls: int) -> str:
    return f"{overs}.{balls}"

def team_setup_kb(game: dict) -> InlineKeyboardMarkup:
    nb_label = "No-Ball: ON ✅" if game["no_ball"] else "No-Ball: OFF ❌"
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
    nb_status = "ON (Team Only)" if game["no_ball"] else "OFF"
    return (
        f"🏟️ **Team vs Team Match Setup**\n"
        f"• **Overs:** `{game['overs_limit']}` | **Wickets:** `{game['max_wickets']}` (Auto All-Out)\n"
        f"• **No-Ball:** `{nb_status}` | **Uneven Teams:** Allowed\n\n"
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

async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🏏 **Cricket Bot Online (24/7)!**\n\n"
        "• `/team_match` — Uneven Teams OK, Overs `1–20`, Manual Wickets + Auto All-Out, No-Ball ON/OFF\n"
        "• `/solo` — Open Solo / 1v1 Lobby (entha mandina join avvacchu)",
        parse_mode="Markdown"
    )

async def team_match_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user = update.effective_user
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
    games[chat_id] = {
        "mode": "solo_lobby",
        "host": user.id,
        "players": {user.id: user.first_name},
        "no_ball": False,
    }
    await update.message.reply_text(
        f"🏏 **Open Solo / 1v1 Lobby** (Host: {user.first_name})\n"
        f"Entha mandina join avvacchu!\n\n"
        f"**Joined (1):** {user.first_name}",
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
        game["moves"] = {}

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
            f"🏏 Striker: **{next_bat}** | 🎯 Bowler: **{next_bowl}**:"
        )
        return False, text

    defending_team = "Team B" if cur_batting == "A" else "Team A"
    text = (
        f"🏁 **MATCH OVER — {reason}!**\n"
        f"Target `{game['target']}` not chased.\n"
        f"🏆 **{defending_team}** won the match!"
    )
    return True, text

async def callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat_id = query.message.chat_id
    user = query.from_user
    data = query.data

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
                "moves": {}
            }
            g = games[chat_id]
            bat_name = a_list[0][1]
            bowl_name = b_list[0][1]
            nb_txt = "ON" if g["no_ball"] else "OFF"

            await query.edit_message_text(
                f"🏟️ **Team Match Started!** (A: {len(a_list)} vs B: {len(b_list)})\n"
                f"Overs: `{g['overs_limit']}` | Max Wkts: `{g['max_wickets']}` (All-Out at `{eff_wkts}`) | No-Ball: `{nb_txt}`\n\n"
                f"**Innings 1 — Team A Batting**\n"
                f"🏏 Striker: **{bat_name}** | 🎯 Bowler: **{bowl_name}**\n"
                f"1–6 select cheyandi:",
                reply_markup=number_kb(),
                parse_mode="Markdown"
            )

    elif game["mode"] == "playing_team" and data.startswith("ball_"):
        num = int(data.split("_")[1])
        bat_list = game["team_a"] if game["batting_team"] == "A" else game["team_b"]
        bowl_list = game["team_b"] if game["batting_team"] == "A" else game["team_a"]

        bat_id, bat_name = bat_list[game["bat_idx"]]
        bowl_id, bowl_name = bowl_list[game["bowl_idx"]]

        if user.id not in (bat_id, bowl_id):
            await query.answer("Prastutam strike batter & bowler matrame move cheyali!", show_alert=True)
            return
        if user.id in game["moves"]:
            await query.answer("Already move chesav!", show_alert=True)
            return

        game["moves"][user.id] = num
        if len(game["moves"]) < 2:
            await query.answer(f"Picked {num}. Waiting for other player...")
            return

        b_num = game["moves"][bat_id]
        bowl_num = game["moves"][bowl_id]
        game["moves"] = {}

        if game["no_ball"] and (random.random() < 0.15):
            game["score"] += 1
            ov_str = format_overs_balls(game["overs"], game["balls"])
            eff_wkts = min(game["max_wickets"], len(bat_list))

            if game["innings"] == 2 and game["score"] >= game["target"]:
                win_team = "Team A" if game["batting_team"] == "A" else "Team B"
                del games[chat_id]
                await query.edit_message_text(
                    f"🚨 **NO BALL!** (+1 Extra Run)\n"
                    f"**Team {game['batting_team']} Score:** `{game['score']}/{game['wickets']}` (`{ov_str}/{game['overs_limit']}` ov)\n\n"
                    f"🏆 **{win_team}** chased the target and won!",
                    parse_mode="Markdown"
                )
                return

            game["bowl_idx"] = (game["bowl_idx"] + 1) % len(bowl_list)
            next_bowl = bowl_list[game["bowl_idx"]][1]
            tgt = f" | Target: `{game['target']}`" if game["target"] else ""
            await query.edit_message_text(
                f"🚨 **NO BALL!** (+1 Run, No Wicket, Ball Not Counted)\n"
                f"🏏 {bat_name}: `{b_num}` | 🎯 {bowl_name}: `{bowl_num}`\n"
                f"Score: **`{game['score']}/{game['wickets']}`** (Max `{eff_wkts}`) | Overs: `{ov_str}/{game['overs_limit']}`{tgt}\n"
                f"Extra Ball — Bowler: **{next_bowl}**:",
                reply_markup=number_kb(),
                parse_mode="Markdown"
            )
            return

        game["balls"] += 1
        if game["balls"] >= 6:
            game["overs"] += 1
            game["balls"] = 0

        ov_str = format_overs_balls(game["overs"], game["balls"])
        eff_wkts = min(game["max_wickets"], len(bat_list))

        if b_num == bowl_num:
            game["wickets"] += 1
            if len(bat_list) > 1:
                game["bat_idx"] = (game["bat_idx"] + 1) % len(bat_list)

            if game["wickets"] >= eff_wkts:
                is_over, msg = end_or_switch_innings(game, "AUTO ALL OUT")
                if is_over:
                    del games[chat_id]
                    await query.edit_message_text(f"☝️ **OUT!** ({b_num} vs {bowl_num})\n\n" + msg, parse_mode="Markdown")
                else:
                    await query.edit_message_text(f"☝️ **OUT!** ({b_num} vs {bowl_num})\n\n" + msg, reply_markup=number_kb(), parse_mode="Markdown")
                return

            if game["overs"] >= game["overs_limit"]:
                is_over, msg = end_or_switch_innings(game, "OVERS COMPLETED")
                if is_over:
                    del games[chat_id]
                    await query.edit_message_text(f"☝️ **OUT!** ({b_num} vs {bowl_num})\n\n" + msg, parse_mode="Markdown")
                else:
                    await query.edit_message_text(f"☝️ **OUT!** ({b_num} vs {bowl_num})\n\n" + msg, reply_markup=number_kb(), parse_mode="Markdown")
                return

            next_bat = bat_list[game["bat_idx"]][1]
            game["bowl_idx"] = (game["bowl_idx"] + 1) % len(bowl_list)
            next_bowl = bowl_list[game["bowl_idx"]][1]
            tgt = f" | Target: `{game['target']}`" if game["target"] else ""
            await query.edit_message_text(
                f"☝️ **WICKET!** {bat_name} OUT ({b_num} vs {bowl_num})\n"
                f"Score: **`{game['score']}/{game['wickets']}`** (All-Out at `{eff_wkts}`) | Overs: `{ov_str}/{game['overs_limit']}`{tgt}\n"
                f"Next Batter: **{next_bat}** | Bowler: **{next_bowl}**:",
                reply_markup=number_kb(),
                parse_mode="Markdown"
            )
        else:
            game["score"] += b_num
            if game["innings"] == 2 and game["score"] >= game["target"]:
                win_team = "Team A" if game["batting_team"] == "A" else "Team B"
                del games[chat_id]
                await query.edit_message_text(
                    f"🏏 {bat_name}: `{b_num}` | 🎯 {bowl_name}: `{bowl_num}`\n"
                    f"Score: **`{game['score']}/{game['wickets']}`** | Overs: `{ov_str}/{game['overs_limit']}` (Target chased!)\n"
                    f"🏆 **{win_team}** won the match!",
                    parse_mode="Markdown"
                )
                return

            if game["overs"] >= game["overs_limit"]:
                is_over, msg = end_or_switch_innings(game, "OVERS COMPLETED")
                if is_over:
                    del games[chat_id]
                    await query.edit_message_text(f"🏏 {bat_name}: `{b_num}` | 🎯 {bowl_name}: `{bowl_num}`\n\n" + msg, parse_mode="Markdown")
                else:
                    await query.edit_message_text(f"🏏 {bat_name}: `{b_num}` | 🎯 {bowl_name}: `{bowl_num}`\n\n" + msg, reply_markup=number_kb(), parse_mode="Markdown")
                return

            game["bowl_idx"] = (game["bowl_idx"] + 1) % len(bowl_list)
            next_bowl = bowl_list[game["bowl_idx"]][1]
            tgt = f" | Target: `{game['target']}`" if game["target"] else ""
            await query.edit_message_text(
                f"🏏 {bat_name}: `{b_num}` | 🎯 {bowl_name}: `{bowl_num}`\n"
                f"Score: **`{game['score']}/{game['wickets']}`** (All-Out at `{eff_wkts}`) | Overs: `{ov_str}/{game['overs_limit']}`{tgt}\n"
                f"Next Bowler: **{next_bowl}**:",
                reply_markup=number_kb(),
                parse_mode="Markdown"
            )

    elif game["mode"] == "solo_lobby":
        if data == "join_solo_pool":
            game["players"][user.id] = user.first_name
            names = ", ".join(game["players"].values())
            await query.edit_message_text(
                f"🏏 **Open Solo / 1v1 Lobby**\nEntha mandina join avvacchu!\n\n"
                f"**Joined ({len(game['players'])}):** {names}",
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
    app.add_handler(CommandHandler("team_match", team_match_cmd))
    app.add_handler(CommandHandler("solo", solo_cmd))
    app.add_handler(CallbackQueryHandler(callbacks))
    print("Cricket Bot is live...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
  
