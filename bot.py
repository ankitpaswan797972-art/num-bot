#!/usr/bin/env python3
import os, sqlite3, re, logging, asyncio, secrets, requests, threading
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters
from flask import Flask

# ======================== CONFIGURATION (SECRETS REMOVED FOR SAFETY) ========================
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
ADMIN_IDS = [int(x) for x in os.environ.get("ADMIN_IDS", "0").split(",") if x]
PHONE_API = os.environ.get("PHONE_API", "")

DB_PATH = "osint_bot.db"
logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger(__name__)

# ======================== FLASK WEB SERVER (FOR 24/7 HOSTING) ========================
app_web = Flask(__name__)
@app_web.route('/')
def home(): return "🚀 Bot is Running 24/7!"
def run_web():
    port = int(os.environ.get('PORT', 8080))
    app_web.run(host='0.0.0.0', port=port)

# ======================== DATABASE SETUP ========================
def get_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    db = get_db(); c = db.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER UNIQUE NOT NULL,
        username TEXT, first_name TEXT, coins INTEGER DEFAULT 10, total_searches INTEGER DEFAULT 0,
        total_referrals INTEGER DEFAULT 0, referral_code TEXT UNIQUE NOT NULL, referred_by TEXT,
        is_blocked INTEGER DEFAULT 0, is_verified INTEGER DEFAULT 0, joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''')
    c.execute('''CREATE TABLE IF NOT EXISTS searches (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, search_type TEXT,
        query_masked TEXT, status TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''')
    c.execute('''CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)''')
    c.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('new_user_bonus', '10')")
    c.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('search_cost', '1')")
    c.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('referral_reward', '5')")
    # Default Admin Username and QR Code (Aap ise admin panel se change kar sakte hain)
    c.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('admin_username', 'redzone')")
    c.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('qr_code_url', 'https://z-cdn-media.chatglm.cn/files/cca4a8c8-3ade-4afe-ac3c-4a59a8322665.jpg?auth_key=1886456230-1b3053b312044416b1e4b2c8b486afaa-0-0494a582c6f24c55c787add85a50c0d1')")
    
    c.execute('''CREATE TABLE IF NOT EXISTS apis (type TEXT PRIMARY KEY, url TEXT, is_active INTEGER DEFAULT 1)''')
    c.execute("INSERT OR IGNORE INTO apis (type, url, is_active) VALUES ('phone_info', ?, 1)", (PHONE_API,))
    db.commit(); db.close()

def get_setting(key, default=''):
    db = get_db(); c = db.cursor()
    c.execute('SELECT value FROM settings WHERE key = ?', (key,))
    row = c.fetchone(); db.close()
    return row['value'] if row else default

def get_api_url(search_type):
    db = get_db(); c = db.cursor()
    c.execute('SELECT url FROM apis WHERE type = ?', (search_type,))
    row = c.fetchone(); db.close()
    return row['url'] if row else None

# ======================== UTILITIES ========================
def mask_query(query, stype):
    return query[:3] + "XXXXXX" + query[-2:] if len(query) >= 10 else query

def validate_input(query, stype):
    query = query.strip()
    if stype == 'phone_info': return bool(re.match(r'^\+?[0-9]{10,15}$', query)), query
    return False, "Invalid"

# ======================== API PROCESSOR ========================
def execute_search(query, stype):
    url_template = get_api_url(stype)
    if not url_template: return "❌ API not configured."
    url = url_template.replace("{query}", query)
    try:
        resp = requests.get(url, timeout=15)
        data = resp.json()
    except Exception as e: return f"❌ API Network Error: {str(e)[:50]}"
    
    def parse_data(d, indent=0):
        msg = ""
        if isinstance(d, dict):
            for k, v in d.items():
                if k.lower() in ['powered_by', 'api_info', 'status', 'success']: continue
                if isinstance(v, (dict, list)):
                    msg += f"{'  '*indent}📌 {k.upper()}:\n"
                    msg += parse_data(v, indent+1)
                else: msg += f"{'  '*indent}• {k}: {v}\n"
        elif isinstance(d, list):
            for item in d: msg += parse_data(item, indent) + "\n"
        else: msg += f"{'  '*indent}{d}\n"
        return msg

    result_msg = parse_data(data)
    return result_msg if result_msg else "❌ No records found."

# ======================== BOT HANDLERS ========================
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user; db = get_db(); c = db.cursor()
    c.execute('SELECT * FROM users WHERE telegram_id = ?', (user.id,)); u = c.fetchone()
    if u and u['is_blocked']: await update.message.reply_text("🚫 You are blocked."); return
    ref_code = None
    if context.args and context.args[0].startswith('ref_'): ref_code = context.args[0][4:]
    if not u:
        own_ref = secrets.token_hex(4).upper(); bonus = int(get_setting('new_user_bonus', 10))
        c.execute('INSERT INTO users (telegram_id, username, first_name, coins, referral_code, referred_by) VALUES (?, ?, ?, ?, ?, ?)', (user.id, user.username, user.first_name, bonus, own_ref, ref_code))
        if ref_code:
            c.execute('SELECT * FROM users WHERE referral_code = ?', (ref_code,)); ref = c.fetchone()
            if ref and ref['telegram_id'] != user.id:
                reward = int(get_setting('referral_reward', 5))
                c.execute('UPDATE users SET coins = coins + ?, total_referrals = total_referrals + 1 WHERE id = ?', (reward, ref['id']))
        db.commit()
    await show_main_menu(update, context)

async def show_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    db = get_db(); c = db.cursor()
    c.execute('SELECT * FROM users WHERE telegram_id = ?', (update.effective_user.id,)); u = c.fetchone(); db.close()
    text = f"🏠 Main Menu\n\n👤 {u['first_name']}\n🪙 Coins: {u['coins']}\n🔍 Searches: {u['total_searches']}\n"
    
    # Naye buttons add kiye hain: Buy Credits, Contact Admin, My Coins
    kb = [
        [InlineKeyboardButton("📱 Number → Info", callback_data="src_phone_info")],
        [InlineKeyboardButton("🪙 Show Credits", callback_data="menu_coins"), InlineKeyboardButton("💰 Buy Credits", callback_data="menu_buy")],
        [InlineKeyboardButton("👥 Refer & Earn", callback_data="menu_refer"), InlineKeyboardButton("📜 History", callback_data="menu_history")],
        [InlineKeyboardButton("👤 Profile", callback_data="menu_profile"), InlineKeyboardButton("📞 Contact Admin", callback_data="menu_contact")]
    ]
    if update.callback_query: await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))
    else: await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(kb))

async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer(); data = q.data; user = update.effective_user
    
    if data == "menu_back" or data == "menu_search": return await show_main_menu(update, context)
    elif data == "src_phone_info":
        context.user_data['stype'] = 'phone_info'
        await q.edit_message_text("📥 Please send the Phone Number:\n\nExample: 987654321")
    elif data == "menu_coins":
        db = get_db(); c = db.cursor(); c.execute('SELECT coins FROM users WHERE telegram_id = ?', (user.id,)); u = c.fetchone(); db.close()
        await q.edit_message_text(f"🪙 Coin Balance\n\n💰 Balance: {u['coins']}\n📋 Search Cost: {get_setting('search_cost')} coin", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="menu_back")]]))
    
    # Naya Buy Credits Button
    elif data == "menu_buy":
        qr_url = get_setting('qr_code_url')
        adm_usr = get_setting('admin_username')
        text = "💰 <b>Buy Credits</b>\n\n1. Scan the QR code below to pay.\n2. After payment, click the button below to contact Admin.\n3. Send your payment screenshot to get credits!"
        kb_buy = [
            [InlineKeyboardButton("📞 Contact Admin", url=f"https://t.me/{adm_usr}")],
            [InlineKeyboardButton("⬅️ Back", callback_data="menu_back")]
        ]
        try:
            # QR Code image bhejne ke liye
            await q.message.reply_photo(photo=qr_url, caption=text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(kb_buy))
        except:
            await q.edit_message_text("❌ QR Code not configured. Ask admin to set it.")
            
    # Naya Contact Admin Button
    elif data == "menu_contact":
        adm_usr = get_setting('admin_username')
        kb_contact = [
            [InlineKeyboardButton("👨‍💻 Message Admin", url=f"https://t.me/{adm_usr}")],
            [InlineKeyboardButton("⬅️ Back", callback_data="menu_back")]
        ]
        await q.edit_message_text("📞 <b>Contact Admin</b>\n\nIf you have any issues or need to buy credits, click the button below to message the admin.", reply_markup=InlineKeyboardMarkup(kb_contact), parse_mode='HTML')
        
    elif data == "menu_refer":
        db = get_db(); c = db.cursor(); c.execute('SELECT * FROM users WHERE telegram_id = ?', (user.id,)); u = c.fetchone(); db.close()
        bot_user = await context.bot.get_me(); link = f"https://t.me/{bot_user.username}?start=ref_{u['referral_code']}"
        await q.edit_message_text(f"👥 Refer & Earn\n\n🔗 Link: {link}\n👥 Referrals: {u['total_referrals']}\n💰 Reward: {get_setting('referral_reward')} coins/referral", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="menu_back")]]))

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user; msg = update.message.text
    
    if user.id in ADMIN_IDS:
        state = context.user_data.get('admin_state')
        if state == 'broadcast':
            db = get_db(); c = db.cursor(); c.execute('SELECT telegram_id FROM users'); users = c.fetchall(); db.close(); sent = 0
            for u in users:
                try: await context.bot.send_message(u['telegram_id'], f"📢 Broadcast:\n\n{msg}"); sent += 1; await asyncio.sleep(0.1)
                except: pass
            context.user_data['admin_state'] = None; return await update.message.reply_text(f"✅ Broadcast sent to {sent} users.")
        elif state == 'addcoins':
            try:
                parts = msg.split(); uid = int(parts[0]); amt = int(parts[1]); db = get_db(); c = db.cursor()
                c.execute('UPDATE users SET coins = coins + ? WHERE telegram_id = ?', (amt, uid)); db.commit(); db.close(); context.user_data['admin_state'] = None
                return await update.message.reply_text(f"✅ Added {amt} coins to {uid}.")
            except: return await update.message.reply_text("❌ Invalid format. Use: UserID Amount")
        elif state == 'set_admin':
            db = get_db(); c = db.cursor()
            # Remove @ if user typed it
            clean_msg = msg.replace("@", "")
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('admin_username', ?)", (clean_msg,))
            db.commit(); db.close(); context.user_data['admin_state'] = None
            return await update.message.reply_text(f"✅ Admin username updated to @{clean_msg}")
        elif state == 'set_qr':
            db = get_db(); c = db.cursor()
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('qr_code_url', ?)", (msg,))
            db.commit(); db.close(); context.user_data['admin_state'] = None
            return await update.message.reply_text("✅ QR Code URL updated!")
    
    stype = context.user_data.get('stype')
    if not stype: return await update.message.reply_text("Use /start to see menu.")
    valid, cleaned = validate_input(msg, stype)
    if not valid: return await update.message.reply_text("❌ Invalid phone number. Try again.")
    
    db = get_db(); c = db.cursor(); c.execute('SELECT * FROM users WHERE telegram_id = ?', (user.id,)); u = c.fetchone()
    cost = int(get_setting('search_cost', 1))
    if u['coins'] < cost: return await update.message.reply_text("❌ Insufficient coins! Use /refer to earn or buy credits.")
    c.execute('UPDATE users SET coins = coins - ?, total_searches = total_searches + 1 WHERE id = ?', (cost, u['id']))
    masked = mask_query(cleaned, stype)
    c.execute('INSERT INTO searches (user_id, search_type, query_masked, status) VALUES (?, ?, ?, ?)', (u['id'], stype, masked, 'success'))
    db.commit(); db.close(); await update.message.reply_text("⏳ Searching...")
    
    result = execute_search(cleaned, stype)
    card = f"┌──────────────────────────┐\n│ 🔍 SEARCH RESULT\n├──────────────────────────┤\n│ 📋 Type: {stype.upper()}\n│ 🔑 Query: {masked}\n└──────────────────────────┘\n\n{result}"
    context.user_data['stype'] = None
    try: await update.message.reply_text(card)
    except: await update.message.reply_text("❌ Error displaying result.")

# ======================== ADMIN PANEL ========================
async def cmd_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if user.id not in ADMIN_IDS: return await update.message.reply_text("🚫 You are not admin.")
    kb = [
        [InlineKeyboardButton("📊 Stats", callback_data="adm_stats"), InlineKeyboardButton("👥 Users", callback_data="adm_users")],
        [InlineKeyboardButton("📢 Broadcast", callback_data="adm_broadcast"), InlineKeyboardButton("🪙 Add Coins", callback_data="adm_addcoins")],
        [InlineKeyboardButton("👨‍💻 Set Admin User", callback_data="adm_set_admin"), InlineKeyboardButton("🖼️ Set QR Code", callback_data="adm_set_qr")],
        [InlineKeyboardButton("🔌 APIs", callback_data="adm_apis")], [InlineKeyboardButton("⚙️ Settings", callback_data="adm_settings")]
    ]
    await update.message.reply_text("🔧 Admin Panel\n\nSelect an option:", reply_markup=InlineKeyboardMarkup(kb))

async def admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer(); data = q.data; user = update.effective_user
    if user.id not in ADMIN_IDS: return
    if data == "adm_stats":
        db = get_db(); c = db.cursor(); c.execute('SELECT COUNT(*) as t FROM users'); tusrs = c.fetchone()['t']
        c.execute('SELECT COUNT(*) as t FROM searches'); tsrcs = c.fetchone()['t']; db.close()
        await q.edit_message_text(f"📊 Stats\n\n👥 Users: {tusrs}\n🔍 Searches: {tsrcs}")
    elif data == "adm_users":
        db = get_db(); c = db.cursor(); c.execute('SELECT * FROM users LIMIT 10'); users = c.fetchall(); db.close()
        msg = "👥 Recent Users:\n\n"
        for u in users: msg += f"ID: {u['telegram_id']} | Name: {u['first_name']} | Coins: {u['coins']}\n"
        await q.edit_message_text(msg)
    elif data == "adm_broadcast":
        await q.edit_message_text("📢 Send the message you want to broadcast."); context.user_data['admin_state'] = 'broadcast'
    elif data == "adm_addcoins":
        await q.edit_message_text("🪙 Send User ID and Amount separated by space.\nExample: 123456789 50"); context.user_data['admin_state'] = 'addcoins'
    elif data == "adm_set_admin":
        await q.edit_message_text("👨‍💻 Send the new Admin Username (without @):"); context.user_data['admin_state'] = 'set_admin'
    elif data == "adm_set_qr":
        await q.edit_message_text("🖼️ Send the new QR Code Image URL:"); context.user_data['admin_state'] = 'set_qr'
    elif data == "adm_apis":
        db = get_db(); c = db.cursor(); c.execute('SELECT * FROM apis'); apis = c.fetchall(); db.close()
        msg = "🔌 APIs Config:\n\n"
        for a in apis: msg += f"• {a['type']}:\n{a['url']}\n\n"
        await q.edit_message_text(msg)
    elif data == "adm_settings":
        bonus = get_setting('new_user_bonus'); cost = get_setting('search_cost'); ref = get_setting('referral_reward'); adm_usr = get_setting('admin_username')
        await q.edit_message_text(f"⚙️ Settings\n\nNew User Bonus: {bonus}\nSearch Cost: {cost}\nReferral Reward: {ref}\nAdmin Contact: @{adm_usr}")

# ======================== MAIN ========================
def main():
    init_db()
    threading.Thread(target=run_web, daemon=True).start()
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start)); app.add_handler(CommandHandler("admin", cmd_admin))
    app.add_handler(CallbackQueryHandler(handle_callback, pattern="^(menu_|src_)"))
    app.add_handler(CallbackQueryHandler(admin_callback, pattern="^adm_"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    print("🚀 Bot is running..."); app.run_polling()

if __name__ == '__main__':
    main()
