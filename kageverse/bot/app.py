"""Thin aiogram 3 adapter: renders controller Screens. All game logic lives in services/ui.controller.
Inline keyboards only; panels are edited in place; one lock per user serializes clicks.
Cross-player notifications (`screen.notify`) and the PvP round-deadline sweep are pushed from here."""
import asyncio, io, logging, os
from collections import defaultdict
from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import CommandStart, Command
from aiogram.types import (CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto,
                           BufferedInputFile, Message)
from ..game import Game
from ..ui.controller import Screen
from ..ui.phase23 import Controller23

log = logging.getLogger("kageverse")
LOCKS = defaultdict(asyncio.Lock)
SWEEP_SECONDS = 20

def markup(screen: Screen):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=b.text, callback_data=b.data) for b in row] for row in screen.buttons])

def caption(s: Screen): return (s.text or "")[:1024]

async def send(msg: Message, s: Screen):
    if s.image: await msg.answer_photo(BufferedInputFile(s.image, "card.png"), caption=caption(s), reply_markup=markup(s))
    else: await msg.answer(s.text, reply_markup=markup(s))

async def edit(cb: CallbackQuery, s: Screen):
    """Edit the existing panel; switch message type (photo <-> text) only when needed."""
    m = cb.message; has_photo = bool(m.photo)
    try:
        if s.image and has_photo:
            await m.edit_media(InputMediaPhoto(media=BufferedInputFile(s.image, "card.png"), caption=caption(s)), reply_markup=markup(s))
        elif not s.image and not has_photo:
            await m.edit_text(s.text, reply_markup=markup(s))
        else:
            await m.delete(); await send(m, s)
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e): raise

async def push(bot: Bot, user_id: int, s: Screen):
    """Delivers a notification screen to another player (private chat id == user id)."""
    if s.text is None: return
    try:
        if s.image: await bot.send_photo(user_id, BufferedInputFile(s.image, "card.png"), caption=caption(s), reply_markup=markup(s))
        else: await bot.send_message(user_id, s.text, reply_markup=markup(s))
    except (TelegramForbiddenError, TelegramBadRequest) as e:
        log.info("notify failed for %s: %s", user_id, e)

async def deliver(bot: Bot, s: Screen):
    for uid, scr in getattr(s, "notify", []) or []:
        await push(bot, uid, scr)

def build(db_path, token, admin_ids):
    game = Game(db_path); ui = Controller23(game, admin_ids=admin_ids)
    bot = Bot(token); dp = Dispatcher()

    @dp.message()
    async def on_message(m: Message):
        if not m.from_user or m.chat.type != "private": return
        async with LOCKS[m.from_user.id]:
            s = await asyncio.to_thread(ui.handle_command, m.from_user.id, m.from_user.username, m.text or "")
            await send(m, s)
        await deliver(bot, s)

    @dp.callback_query()
    async def on_cb(cb: CallbackQuery):
        async with LOCKS[cb.from_user.id]:
            s = await asyncio.to_thread(ui.handle_callback, cb.from_user.id, cb.from_user.username, cb.data or "")
            await cb.answer(s.alert, show_alert=bool(s.alert) and s.text is None)
            if s.text is not None: await edit(cb, s)
        await deliver(bot, s)

    async def sweeper():
        """Resolves overdue PvP rounds (AFK handling) and tells both players."""
        while True:
            await asyncio.sleep(SWEEP_SECONDS)
            try:
                for uid, scr in await asyncio.to_thread(ui.sweep): await push(bot, uid, scr)
            except Exception:
                log.exception("sweep failed")

    @dp.startup()
    async def on_start():
        asyncio.create_task(sweeper())
    return bot, dp

async def main():
    logging.basicConfig(level=logging.INFO)
    token = os.environ["KV_BOT_TOKEN"]
    admins = {int(x) for x in os.environ.get("KV_ADMIN_IDS", "").split(",") if x.strip()}
    bot, dp = build(os.environ.get("KV_DB", "kageverse.db"), token, admins)
    await dp.start_polling(bot)
