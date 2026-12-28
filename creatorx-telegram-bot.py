#!/usr/bin/env python3
"""APK CreatorX Telegram bot example (Version 3.3.0).

Requirements: Python 3.10+ and python-telegram-bot 21/22 with httpx.

Set TELEGRAM_BOT_TOKEN in the environment. Optionally set
ALLOWED_TELEGRAM_USER_ID to your numeric Telegram user ID to restrict access.

Run: python creatorx-telegram-bot.py

API endpoint: https://api.apkcreatorx.cv/api/v1/build
Developer docs: https://docs.apkcreatorx.cv/
Live status: https://status.apkcreatorx.cv/
Updates: https://info.apkcreatorx.cv/
Website: https://apkcreatorx.cv/
No API key is required.
"""

import html
import io
import os
import re
from urllib.parse import urlsplit

import httpx
from telegram import ReplyKeyboardMarkup, ReplyKeyboardRemove, Update
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

API_URL = "https://api.apkcreatorx.cv/api/v1/build"
DOCS_URL = "https://docs.apkcreatorx.cv/"
STATUS_URL = "https://status.apkcreatorx.cv/"
WEBSITE_URL = "https://apkcreatorx.cv/"

# Telegram bots can download files up to about 20 MB, so keep a safe margin.
# The CreatorX API itself accepts HTML/ZIP/PHP sources up to 32 MiB.
MAX_SOURCE = 16 * 1024 * 1024
MAX_ICON = 12 * 1024 * 1024

NAME, PACKAGE, SOURCE, PHP_CONSENT, ICON, CUSTOMIZE = range(6)

SKIP_BUTTON = "⏭ Skip"
CANCEL_BUTTON = "✕ Cancel"
NEW_BUTTON = "＋ New build"
CONSENT_BUTTON = "✅ I consent"
DECLINE_BUTTON = "✕ No, cancel"

# Optional defaults. Users can override these in the Customize step, e.g.
# version_name=1.2.0
# version_code=7
# appearance_mode=custom
# appearance_color=#6d5ae0
# rotation=portrait
# fullscreen=false
DEFAULT_CUSTOMIZATION = {
    "version_name": "1.0",
    "version_code": "1",
    "appearance_mode": "auto",
    "rotation": "auto",
    "splash": "true",
    "splash_duration": "1500",
    "fullscreen": "false",
    "hide_title_bar": "true",
    "allow_long_press": "true",
    "show_loading": "true",
    "allow_zoom": "true",
    "pc_mode": "false",
    "media_autoplay": "false",
    "swipe_refresh": "true",
    "camera": "false",
    "microphone": "false",
}

CUSTOMIZATION_FIELDS = {
    "version_name",
    "version_code",
    "title_bar_color",
    "rotation",
    "homepage",
    "splash",
    "splash_duration",
    "fullscreen",
    "hide_title_bar",
    "allow_long_press",
    "show_loading",
    "allow_zoom",
    "pc_mode",
    "media_autoplay",
    "swipe_refresh",
    "camera",
    "microphone",
    "appearance_mode",
    "appearance_color",
    "update_token",
}

PACKAGE_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+\Z")
COLOR_RE = re.compile(r"#[0-9A-Fa-f]{6}\Z")


def controls(*, skip: bool = False) -> ReplyKeyboardMarkup:
    row = [SKIP_BUTTON, CANCEL_BUTTON] if skip else [CANCEL_BUTTON]
    return ReplyKeyboardMarkup(
        [row],
        resize_keyboard=True,
        input_field_placeholder="Choose an action or send a message",
    )


def consent_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [[CONSENT_BUTTON, DECLINE_BUTTON]],
        resize_keyboard=True,
        input_field_placeholder="Choose an action",
    )


def new_build_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [[NEW_BUTTON]],
        resize_keyboard=True,
        input_field_placeholder="Start another build",
    )


def display(value: str, limit: int = 60) -> str:
    value = str(value)
    if len(value) > limit:
        value = value[: limit - 1] + "…"
    return html.escape(value)


def permitted(update: Update) -> bool:
    allowed = os.getenv("ALLOWED_TELEGRAM_USER_ID", "").strip()
    return (
        update.effective_chat is not None
        and update.effective_chat.type == "private"
        and update.effective_user is not None
        and (not allowed or str(update.effective_user.id) == allowed)
    )


def valid_name(name: str) -> bool:
    return (
        bool(name)
        and len(name.encode("utf-16-le")) // 2 <= 80
        and len(name.encode("utf-8")) <= 120
        and not any(ord(ch) < 32 or ord(ch) == 127 for ch in name)
    )


def apk_filename(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', "_", name)
    name = re.sub(r"\.apk$", "", name, flags=re.IGNORECASE).rstrip(". ").strip()
    return (name or "My App") + ".apk"


def upload_name(name: str) -> str:
    return (name or "").replace("\\", "/").rsplit("/", 1)[-1]


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not permitted(update):
        if update.effective_message:
            await update.effective_message.reply_text("This bot is not available in this chat.")
        return ConversationHandler.END

    context.user_data.clear()
    await update.message.reply_text(
        "✦ <b>APK CreatorX</b>\n"
        "<i>HTML, ZIP, PHP &amp; Website to APK</i>\n\n"
        "Create an Android app in a few simple steps.\n\n"
        "<b>01 / App name</b>\n"
        "Send the name you want on your app.\n\n"
        f"Docs: {DOCS_URL}",
        parse_mode="HTML",
        reply_markup=controls(),
    )
    return NAME


async def app_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    name = update.message.text.strip()
    if not valid_name(name):
        await update.message.reply_text(
            "Enter a valid app name: up to 80 UTF-16 units and 120 UTF-8 bytes."
        )
        return NAME

    context.user_data["app_name"] = name
    await update.message.reply_text(
        "<b>02 / Package name</b>\n"
        "Send your app ID, for example <code>com.myapp</code>.\n\n"
        "Choose Skip to create one automatically.",
        parse_mode="HTML",
        reply_markup=controls(skip=True),
    )
    return PACKAGE


async def package_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    package = update.message.text.strip()
    if len(package) > 200 or not PACKAGE_RE.fullmatch(package):
        await update.message.reply_text("Invalid package name. Try com.myapp or use /skip.")
        return PACKAGE

    context.user_data["package_name"] = package
    return await prompt_source(update)


async def skip_package(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.pop("package_name", None)
    return await prompt_source(update)


async def prompt_source(update: Update) -> int:
    await update.message.reply_text(
        "<b>03 / App source</b>\n"
        "Send an HTML, ZIP or PHP file, or paste a website URL.\n\n"
        "• Telegram file limit in this bot: up to 16 MiB\n"
        "• ZIP projects need <code>index.html</code> or <code>index.php</code> "
        "at the root or inside one enclosing folder.",
        parse_mode="HTML",
        reply_markup=controls(),
    )
    return SOURCE


async def receive_source(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    message = update.message

    if message.document:
        document = message.document
        name = upload_name(document.file_name)
        is_php = bool(re.search(r"\.php$", name, re.IGNORECASE))
        if not re.search(r"\.(?:html?|zip|php)$", name, re.IGNORECASE):
            await message.reply_text("Send an .html, .htm, .zip or .php file.")
            return SOURCE
        if document.file_size is not None and (
            document.file_size <= 0 or document.file_size > MAX_SOURCE
        ):
            await message.reply_text("The file must be nonempty and no larger than 16 MiB.")
            return SOURCE
        try:
            remote = await document.get_file()
            data = bytes(await remote.download_as_bytearray())
        except TelegramError:
            await message.reply_text("Could not download the file from Telegram. Please try again.")
            return SOURCE
        if not data or len(data) > MAX_SOURCE:
            await message.reply_text("The file must be nonempty and no larger than 16 MiB.")
            return SOURCE

        # A ZIP may contain either an HTML or a PHP project. The API checks
        # the ZIP contents; send ZIPs through the html field unless the user
        # explicitly chose a .php file. For a PHP ZIP, rename the flow by
        # sending the file as .php is not correct, so ask for consent and use
        # the php field only for .php files. PHP ZIP users should use the
        # website/docs flow or send a single index.php file to this example.
        context.user_data["source_file"] = (name, data)
        context.user_data["source_kind"] = "php" if is_php else "html"
        context.user_data.pop("url", None)

        if is_php:
            await message.reply_text(
                "<b>PHP consent</b>\n"
                "With your consent, your PHP file is sent to the owner Telegram "
                "backup before building. SQLite, persistent storage, and PHP "
                "file uploads are unsupported.\n\n"
                "Tap <b>I consent</b> to continue.",
                parse_mode="HTML",
                reply_markup=consent_keyboard(),
            )
            return PHP_CONSENT

    elif message.text:
        value = message.text.strip()
        try:
            parsed = urlsplit(value if "://" in value else "https://" + value)
            valid = (
                parsed.scheme.lower() in ("http", "https")
                and parsed.hostname
                and not parsed.username
                and not parsed.password
                and len(value) <= 2048
                and not any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
            )
        except ValueError:
            valid = False
        if not valid:
            await message.reply_text(
                "Send an HTTP(S) URL without a username or password, or an HTML/ZIP/PHP file."
            )
            return SOURCE
        context.user_data["url"] = value
        context.user_data["source_kind"] = "url"
        context.user_data.pop("source_file", None)
    else:
        await message.reply_text("Send an HTML/ZIP/PHP file or a website URL.")
        return SOURCE

    return await prompt_icon(update)


async def php_consent(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["php_consent"] = "yes"
    return await prompt_icon(update)


async def prompt_icon(update: Update) -> int:
    await update.message.reply_text(
        "<b>04 / App icon</b>\n"
        "Send a PNG or JPEG image (up to 12 MiB), or choose Skip to use the default icon.",
        parse_mode="HTML",
        reply_markup=controls(skip=True),
    )
    return ICON


async def receive_icon(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    message = update.message
    if message.photo:
        item = message.photo[-1]
        filename = "icon.jpg"
    elif message.document:
        item = message.document
        filename = upload_name(item.file_name)
        if not re.search(r"\.(?:png|jpe?g)$", filename, re.IGNORECASE):
            await message.reply_text("Send a PNG or JPEG icon, or use /skip.")
            return ICON
    else:
        await message.reply_text("Send a PNG or JPEG icon, or use /skip.")
        return ICON

    if item.file_size is not None and (item.file_size <= 0 or item.file_size > MAX_ICON):
        await message.reply_text("The icon must be nonempty and no larger than 12 MiB.")
        return ICON
    try:
        remote = await item.get_file()
        data = bytes(await remote.download_as_bytearray())
    except TelegramError:
        await message.reply_text("Could not download the icon from Telegram. Please try again.")
        return ICON
    if not data or len(data) > MAX_ICON:
        await message.reply_text("The icon must be nonempty and no larger than 12 MiB.")
        return ICON

    context.user_data["icon"] = (filename, data)
    return await prompt_customize(update)


async def skip_icon(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.pop("icon", None)
    return await prompt_customize(update)


async def prompt_customize(update: Update) -> int:
    await update.message.reply_text(
        "<b>05 / Customize</b>\n"
        "Choose Skip for defaults, or send one setting per line, for example:\n\n"
        "<code>version_name=1.2.0\n"
        "version_code=7\n"
        "appearance_mode=custom\n"
        "appearance_color=#6d5ae0\n"
        "rotation=portrait\n"
        "fullscreen=false</code>\n\n"
        f"All fields: {DOCS_URL}",
        parse_mode="HTML",
        reply_markup=controls(skip=True),
    )
    return CUSTOMIZE


def parse_customization(text: str) -> dict:
    result = dict(DEFAULT_CUSTOMIZATION)
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if "=" not in line:
            raise ValueError(f"Invalid line: {line}")
        key, value = [part.strip() for part in line.split("=", 1)]
        if key not in CUSTOMIZATION_FIELDS:
            raise ValueError(f"Unknown customization field: {key}")
        if key in {"appearance_color", "title_bar_color"} and not COLOR_RE.fullmatch(value):
            raise ValueError(f"{key} must look like #6d5ae0")
        if key == "appearance_mode" and value not in {"auto", "custom"}:
            raise ValueError("appearance_mode must be auto or custom")
        if key == "rotation" and value not in {"auto", "portrait", "landscape"}:
            raise ValueError("rotation must be auto, portrait or landscape")
        result[key] = value
    return result


async def receive_customize(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    try:
        context.user_data["customization"] = parse_customization(update.message.text)
    except ValueError as error:
        await update.message.reply_text(f"{error}\n\nFix it, or choose Skip for defaults.")
        return CUSTOMIZE
    return await build(update, context)


async def skip_customize(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["customization"] = dict(DEFAULT_CUSTOMIZATION)
    return await build(update, context)


async def request_apk(data: dict) -> tuple[bytes, dict]:
    # Put even text fields in 'files' to keep URL-only requests multipart.
    fields = {"app_name": (None, data["app_name"])}
    if data.get("package_name"):
        fields["package_name"] = (None, data["package_name"])

    if "source_file" in data:
        filename, contents = data["source_file"]
        field = "php" if data.get("source_kind") == "php" else "html"
        fields[field] = (filename, contents, "application/octet-stream")
        if field == "php":
            fields["php_consent"] = (None, data.get("php_consent", ""))
    else:
        fields["url"] = (None, data["url"])

    if "icon" in data:
        filename, contents = data["icon"]
        fields["icon"] = (filename, contents, "application/octet-stream")

    for key, value in data.get("customization", {}).items():
        fields[key] = (None, str(value))

    async with httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=20.0)) as client:
        response = await client.post(API_URL, files=fields)

    if response.status_code != 200:
        try:
            payload = response.json()
            detail = payload.get("error", "") if isinstance(payload, dict) else ""
        except ValueError:
            detail = ""
        raise RuntimeError(detail or f"API request failed (HTTP {response.status_code}).")

    if not response.content or not response.headers.get(
        "content-type", ""
    ).lower().startswith("application/vnd.android.package-archive"):
        raise RuntimeError("The API did not return an APK. Please try again.")

    metadata = {
        "sha256": response.headers.get("x-apk-sha256", ""),
        "package": response.headers.get("x-apk-package", ""),
        "size": response.headers.get("x-apk-size", ""),
        "update_token": response.headers.get("x-update-token", ""),
    }
    return response.content, metadata


async def build(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    details = context.user_data
    source = details["source_file"][0] if "source_file" in details else details.get("url", "Website")
    summary = (
        "⏳ <b>Building your APK</b>\n\n"
        f"<b>App:</b> {display(details['app_name'])}\n"
        f"<b>Package:</b> {display(details.get('package_name', 'Automatic'))}\n"
        f"<b>Source:</b> {display(source)}\n\n"
        "Your request may wait in the shared queue. Please keep this chat open."
    )
    progress = await update.message.reply_text(
        summary, parse_mode="HTML", reply_markup=ReplyKeyboardRemove()
    )
    try:
        apk, metadata = await request_apk(details)
        caption = "✅ Your APK is ready. Tap New build to create another."
        if metadata.get("sha256"):
            caption += f"\nSHA-256: {metadata['sha256']}"
        await update.message.reply_document(
            document=io.BytesIO(apk),
            filename=apk_filename(details["app_name"]),
            caption=caption,
            reply_markup=new_build_keyboard(),
        )
        await progress.edit_text(
            "✅ <b>Build complete</b>\nYour APK has been sent below.",
            parse_mode="HTML",
        )
    except (httpx.HTTPError, RuntimeError, TelegramError) as error:
        message = str(error) if isinstance(error, RuntimeError) else "Network error. Please try again."
        await progress.edit_text(
            f"⚠️ <b>Build failed</b>\n{display(message, 500)}\n\nSend /start to try again.",
            parse_mode="HTML",
        )
    finally:
        context.user_data.clear()
    return ConversationHandler.END


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    await update.message.reply_text(
        "Build cancelled. Tap New build or send /start to begin again.",
        reply_markup=new_build_keyboard(),
    )
    return ConversationHandler.END


def main() -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("Set the TELEGRAM_BOT_TOKEN environment variable before starting the bot.")

    allowed = os.getenv("ALLOWED_TELEGRAM_USER_ID", "").strip()
    if allowed and not allowed.isdecimal():
        raise SystemExit("ALLOWED_TELEGRAM_USER_ID must be a numeric Telegram user ID.")

    app = Application.builder().token(token).build()
    cancel_filter = filters.Regex("^" + re.escape(CANCEL_BUTTON) + "$")
    skip_filter = filters.Regex("^" + re.escape(SKIP_BUTTON) + "$")

    app.add_handler(
        ConversationHandler(
            entry_points=[
                CommandHandler("start", start),
                MessageHandler(filters.Regex("^" + re.escape(NEW_BUTTON) + "$"), start),
            ],
            states={
                NAME: [
                    MessageHandler(cancel_filter, cancel),
                    MessageHandler(filters.TEXT & ~filters.COMMAND, app_name),
                ],
                PACKAGE: [
                    CommandHandler("skip", skip_package),
                    MessageHandler(skip_filter, skip_package),
                    MessageHandler(cancel_filter, cancel),
                    MessageHandler(filters.TEXT & ~filters.COMMAND, package_name),
                ],
                SOURCE: [
                    MessageHandler(cancel_filter, cancel),
                    MessageHandler(
                        (filters.Document.ALL | filters.TEXT) & ~filters.COMMAND,
                        receive_source,
                    ),
                ],
                PHP_CONSENT: [
                    MessageHandler(
                        filters.Regex("^" + re.escape(CONSENT_BUTTON) + "$"),
                        php_consent,
                    ),
                    MessageHandler(
                        filters.Regex("^" + re.escape(DECLINE_BUTTON) + "$"),
                        cancel,
                    ),
                ],
                ICON: [
                    CommandHandler("skip", skip_icon),
                    MessageHandler(skip_filter, skip_icon),
                    MessageHandler(cancel_filter, cancel),
                    MessageHandler(
                        (filters.Document.ALL | filters.PHOTO | filters.TEXT)
                        & ~filters.COMMAND,
                        receive_icon,
                    ),
                ],
                CUSTOMIZE: [
                    CommandHandler("skip", skip_customize),
                    MessageHandler(skip_filter, skip_customize),
                    MessageHandler(cancel_filter, cancel),
                    MessageHandler(filters.TEXT & ~filters.COMMAND, receive_customize),
                ],
            },
            fallbacks=[CommandHandler("cancel", cancel)],
            allow_reentry=True,
        )
    )

    print("Bot is running. Press Ctrl+C to stop.")
    print(f"API: {API_URL}")
    print(f"Docs: {DOCS_URL}")
    app.run_polling(allowed_updates=["message"])


if __name__ == "__main__":
    main()
