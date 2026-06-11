import os
import json
import asyncio
from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    CallbackQueryHandler,
    filters
)

# Import PDF module functions and constants
from pdf import (
    get_pdf_info,
    convert_pdf_to_images,
    create_zip_from_images,
    parse_page_range,
    user_states,
    batch_states,
    LARGE_PDF_PAGES,
    LARGE_PDF_SIZE_MB
)

# Import database functions
from db import get_random_fact, get_random_love

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
try:
    ADMIN_IDS = json.loads(os.getenv("ADMIN_CHAT_ID", "[]"))
    if isinstance(ADMIN_IDS, int):
        ADMIN_IDS = [ADMIN_IDS]
except (json.JSONDecodeError, TypeError):
    raw_val = os.getenv("ADMIN_CHAT_ID", "").replace("[", "").replace("]", "")
    ADMIN_IDS = [int(x.strip()) for x in raw_val.split(",") if x.strip().isdigit()]

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    user_id = user.id
    username = user.username or user.first_name

    if user_id in ADMIN_IDS:
        print(f"✅ Authorized admin access: {username} (ID: {user_id})")
        await update.message.reply_text(
            "👋 *Welcome to the PDF to Image & Trading Bot!*\n\n"
            "Here is what I can do for you:\n"
            "1. 📸 *Smart PDF Preview*: Automatically displays the first page of any uploaded PDF.\n"
            "2. 🖼 *Selective Conversion*: Convert specific pages or ranges of pages.\n"
            "3. 📦 *Batch Export*: Group multiple uploaded PDFs and convert them all or export as ZIPs.\n"
            "4. 📊 *Trading Assistant*: Process trade indicators and logging.\n\n"
            "💬 *Available Commands*:\n"
            "• `/start` - Start the bot and display this help menu\n"
            "• `/convert <pages>` - Convert specific pages of the active PDF (e.g., `/convert 1`, `/convert 3-5`, `/convert 1,3,5`)\n"
            "• `/fact` - Get a random fact from the database\n"
            "• `/love` - Get a random love statement from the database\n\n"
            "Simply upload a PDF document (`.pdf`) to begin!",
            parse_mode="Markdown"
        )
    else:
        print(f"⚠️ Unauthorized access attempt: {username} (ID: {user_id})")
        await update.message.reply_text("❌ You are not authorized to use this bot.")

async def process_batch_flow(user_id: int, context: ContextTypes.DEFAULT_TYPE):
    """
    Process accumulated PDFs for batch operations once the timer expires.
    """
    state = batch_states.get(user_id)
    if not state or not state.get("files"):
        return
    
    files = state["files"]
    chat_id = state["chat_id"]
    
    # Clean up the entry from active batch status tracker
    if user_id in batch_states:
        del batch_states[user_id]
        
    num_files = len(files)
    if num_files == 1:
        # Single file flow: analyze it and prompt user
        await show_single_pdf_analysis(user_id, files[0], chat_id, context)
        return
        
    # Multi-file batch flow
    # Save the batch list to the user_states to refer back in action callbacks
    user_states[user_id] = {
        "type": "batch",
        "files": files
    }
    
    file_list_str = "\n".join([f"• {f['name']} ({f['size'] / (1024*1024):.2f} MB)" for f in files])
    text = (
        f"📄 *{num_files} PDFs detected*\n\n"
        f"{file_list_str}\n\n"
        f"Choose an action:"
    )
    
    keyboard = [
        [
            InlineKeyboardButton("🖼 Convert All", callback_name="batch_convert_all", callback_data="batch_all"),
            InlineKeyboardButton("📦 Export ZIP", callback_name="batch_export_zip", callback_data="batch_zip")
        ],
        [
            InlineKeyboardButton("⚙️ Settings", callback_data="batch_settings"),
            InlineKeyboardButton("❌ Cancel", callback_data="cancel_action")
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await context.bot.send_message(
        chat_id=chat_id,
        text=text,
        parse_mode="Markdown",
        reply_markup=reply_markup
    )

async def show_single_pdf_analysis(user_id: int, file_info: dict, chat_id: int, context: ContextTypes.DEFAULT_TYPE):
    """
    Displays metadata and options for a single uploaded PDF.
    Also automatically runs a smart preview of the first page to "wow" the user.
    """
    file_path = file_info["path"]
    filename = file_info["name"]
    
    # Get PDF Info
    pages, size = get_pdf_info(file_path)
    size_mb = size / (1024 * 1024)
    
    # Store this context for the user state
    user_states[user_id] = {
        "type": "single",
        "file_path": file_path,
        "filename": filename,
        "pages": pages,
        "size_mb": size_mb
    }
    
    is_large = pages > LARGE_PDF_PAGES or size_mb > LARGE_PDF_SIZE_MB
    
    text = (
        f"📄 *Document Detected*\n\n"
        f"*File:* {filename}\n"
        f"*Size:* {size_mb:.2f} MB\n"
        f"*Pages:* {pages}\n"
    )
    
    if is_large:
        text += f"\n⚠️ *Large PDF detected*\nChoose:"
        
    keyboard = []
    if is_large:
        keyboard.append([
            InlineKeyboardButton("🖼 First 10 Pages", callback_data="single_first_10"),
            InlineKeyboardButton("🖼 Custom Pages", callback_data="single_custom")
        ])
        keyboard.append([
            InlineKeyboardButton("🖼 All Pages", callback_data="single_all"),
            InlineKeyboardButton("📸 Generate Preview", callback_data="single_preview")
        ])
    else:
        # Standard size PDF keyboard
        keyboard.append([
            InlineKeyboardButton("🖼 Convert All Pages", callback_data="single_all"),
            InlineKeyboardButton("🖼 Custom Pages", callback_data="single_custom")
        ])
        keyboard.append([
            InlineKeyboardButton("📸 Generate Preview (Pages 1-3)", callback_data="single_preview")
        ])
    
    keyboard.append([InlineKeyboardButton("❌ Cancel", callback_data="cancel_action")])
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    # Auto-generate smart preview of the first page to show first
    preview_msg = None
    try:
        preview_imgs = convert_pdf_to_images(file_path, page_numbers=[1])
        if preview_imgs:
            page_num, img_bytes = preview_imgs[0]
            preview_msg = await context.bot.send_photo(
                chat_id=chat_id,
                photo=img_bytes
            )
    except Exception as e:
        print(f"Failed to generate smart preview: {e}")
        
    await context.bot.send_message(
        chat_id=chat_id,
        text=text,
        parse_mode="Markdown",
        reply_markup=reply_markup,
        reply_to_message_id=preview_msg.message_id if preview_msg else None
    )

async def check_media(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    user_id = user.id
    username = user.username or user.first_name

    # Check if the user is authorized first
    if user_id not in ADMIN_IDS:
        print(f"⚠️ Unauthorized media attempt: {username} (ID: {user_id})")
        await update.message.reply_text("❌ You are not authorized to use this bot.")
        return

    message = update.message
    
    # Check if this is a PDF document
    if message.document and (
        message.document.mime_type == "application/pdf" or 
        (message.document.file_name and message.document.file_name.lower().endswith(".pdf"))
    ):
        status_msg = await message.reply_text("📥 Downloading PDF document info...")
        try:
            tg_file = await context.bot.get_file(message.document.file_id, read_timeout=120, write_timeout=120, connect_timeout=120)
            # Create temp file to save PDF
            import tempfile
            temp_dir = tempfile.gettempdir()
            filename = message.document.file_name or "document.pdf"
            file_path = os.path.join(temp_dir, f"{message.document.file_id}_{filename}")
            
            await tg_file.download_to_drive(file_path, read_timeout=120, write_timeout=120, connect_timeout=120)
            await status_msg.delete()
            
            # Add to batch
            if user_id not in batch_states:
                batch_states[user_id] = {
                    "files": [],
                    "chat_id": message.chat_id,
                    "timer": None
                }
            
            # Cancel any existing timer to wait for next file in batch
            if batch_states[user_id]["timer"]:
                batch_states[user_id]["timer"].cancel()
                
            batch_states[user_id]["files"].append({
                "path": file_path,
                "name": filename,
                "size": message.document.file_size or 0
            })
            
            # Setup timer for batch processing (e.g. wait 2 seconds for more PDFs)
            async def wait_and_process():
                await asyncio.sleep(2.0)
                await process_batch_flow(user_id, context)
                
            batch_states[user_id]["timer"] = asyncio.create_task(wait_and_process())
            
        except Exception as e:
            print(f"Error handling PDF upload: {e}")
            await status_msg.edit_text(f"❌ Failed to process PDF: {e}")
        return

    # Non-PDF standard media information logging
    media_type = None
    file_id = None
    file_size = None
    extra_info = ""

    if message.photo:
        media_type = "Photo 📸"
        photo_file = message.photo[-1]
        file_id = photo_file.file_id
        file_size = photo_file.file_size
    elif message.video:
        media_type = "Video 🎥"
        file_id = message.video.file_id
        file_size = message.video.file_size
        extra_info = f"• Duration: {message.video.duration}s\n"
    elif message.audio:
        media_type = "Audio 🎵"
        file_id = message.audio.file_id
        file_size = message.audio.file_size
        extra_info = f"• Title: {message.audio.title or 'Unknown'}\n• Performer: {message.audio.performer or 'Unknown'}\n"
    elif message.document:
        media_type = "Document 📄"
        file_id = message.document.file_id
        file_size = message.document.file_size
        extra_info = f"• File Name: {message.document.file_name or 'Unknown'}\n• Mime Type: {message.document.mime_type or 'Unknown'}\n"
    elif message.voice:
        media_type = "Voice Note 🎙️"
        file_id = message.voice.file_id
        file_size = message.voice.file_size
        extra_info = f"• Duration: {message.voice.duration}s\n"
    elif message.video_note:
        media_type = "Video Note 📹"
        file_id = message.video_note.file_id
        file_size = message.video_note.file_size
        extra_info = f"• Duration: {message.video_note.duration}s\n"
    elif message.sticker:
        media_type = "Sticker 🏷️"
        file_id = message.sticker.file_id
        file_size = message.sticker.file_size
        extra_info = f"• Emoji: {message.sticker.emoji or 'None'}\n• Is Animated: {message.sticker.is_animated}\n"
    elif message.text:
        # Check if user has a pending custom page range conversion state active
        state = user_states.get(user_id)
        if state and state.get("awaiting_custom_pages"):
            # Process input text as custom page range
            await handle_custom_pages_input(update, context, message.text)
            return
            
        media_type = "Text / Emoji 💬"
        file_id = None
        file_size = None
        extra_info = f"• Content: {message.text}\n"

    if media_type:
        size_str = f"• File Size: {file_size / (1024*1024):.2f} MB\n" if file_size else ""
        id_str = f"• File ID: {file_id[:15]}...\n" if file_id else ""
        response_text = (
            f"✅ You have sent a {media_type}\n"
            f"{id_str}"
            f"{size_str}"
            f"{extra_info}"
        )
        print(f"📦 Received {media_type} from {username} (ID: {user_id})")
        await update.message.reply_text(response_text)

async def convert_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handle the /convert command.
    Examples:
    /convert 1
    /convert 3-5
    /convert 1,4,8
    """
    user = update.effective_user
    user_id = user.id
    
    if user_id not in ADMIN_IDS:
        await update.message.reply_text("❌ You are not authorized to use this bot.")
        return
        
    state = user_states.get(user_id)
    if not state or state.get("type") != "single":
        await update.message.reply_text("❌ No active single PDF conversion context found. Upload a PDF first!")
        return
        
    if not context.args:
        await update.message.reply_text(
            "Please specify the pages you want to convert.\n"
            "Example:\n"
            "`/convert 1`\n"
            "`/convert 3-5`\n"
            "`/convert 1,4,8`",
            parse_mode="Markdown"
        )
        return
        
    range_str = " ".join(context.args)
    await execute_conversion_for_pages(update.message, context, state, range_str)

async def handle_custom_pages_input(update: Update, context: ContextTypes.DEFAULT_TYPE, range_str: str):
    """
    Handle custom page input when user sends it as a standard text message.
    """
    user_id = update.effective_user.id
    state = user_states.get(user_id)
    
    # Reset awaiting state
    state["awaiting_custom_pages"] = False
    
    await execute_conversion_for_pages(update.message, context, state, range_str)

async def execute_conversion_for_pages(message, context, state, range_str: str):
    """
    Helper function to parse pages, convert them, and send to the user.
    """
    file_path = state["file_path"]
    filename = state["filename"]
    pages_count = state["pages"]
    
    pages = parse_page_range(range_str, pages_count)
    if not pages:
        await message.reply_text(
            f"❌ Invalid page range. Please provide numbers within 1 and {pages_count}.\n"
            f"Example: `1-3,5`"
        )
        return
        
    status_msg = await message.reply_text(f"⏳ Converting pages {pages} to images...")
    
    # Run CPU intensive conversion in a separate executor thread
    loop = asyncio.get_running_loop()
    try:
        images = await loop.run_in_executor(
            None,
            convert_pdf_to_images,
            file_path,
            pages
        )
        
        if not images:
            await status_msg.edit_text("❌ No pages could be converted.")
            return
            
        await status_msg.edit_text(f"📤 Sending {len(images)} converted page images...")
        
        # If sending multiple images, we can send them as a media group
        if len(images) <= 10:
            media_group = []
            for page_num, img_bytes in images:
                media_group.append(
                    InputMediaPhoto(media=img_bytes)
                )
            await message.reply_media_group(media=media_group)
        else:
            # Send as ZIP if there are more than 10 pages
            zip_bytes = await loop.run_in_executor(
                None,
                create_zip_from_images,
                images,
                os.path.splitext(filename)[0]
            )
            await message.reply_document(
                document=zip_bytes,
                filename=f"{os.path.splitext(filename)[0]}_pages.zip",
                caption=f"📦 Exported {len(images)} pages in ZIP"
            )
            
        await status_msg.delete()
        
    except Exception as e:
        print(f"Error during page conversion: {e}")
        await status_msg.edit_text(f"❌ Conversion failed: {e}")

async def handle_callback_query(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handles keyboard button interaction callbacks.
    """
    query = update.callback_query
    await query.answer()
    
    user_id = query.from_user.id
    if user_id not in ADMIN_IDS:
        await query.message.reply_text("❌ You are not authorized.")
        return
        
    state = user_states.get(user_id)
    if not state:
        await query.message.reply_text("❌ Session has expired. Please upload the PDF again.")
        return
        
    data = query.data
    
    if data == "cancel_action":
        if user_id in user_states:
            del user_states[user_id]
        await query.message.edit_text("❌ Operation cancelled.")
        return
        
    if state["type"] == "single":
        file_path = state["file_path"]
        filename = state["filename"]
        pages_count = state["pages"]
        
        if data == "single_first_10":
            pages_to_convert = list(range(1, min(11, pages_count + 1)))
            await query.message.edit_text("⏳ Processing first 10 pages...")
            await execute_conversion_for_pages(query.message, context, state, f"1-{min(10, pages_count)}")
            
        elif data == "single_all":
            await query.message.edit_text("⏳ Processing all pages...")
            await execute_conversion_for_pages(query.message, context, state, f"1-{pages_count}")
            
        elif data == "single_preview":
            await query.message.edit_text("⏳ Generating smart preview...")
            pages_to_convert = list(range(1, min(4, pages_count + 1)))
            await execute_conversion_for_pages(query.message, context, state, f"1-{min(3, pages_count)}")
            
        elif data == "single_custom":
            state["awaiting_custom_pages"] = True
            await query.message.edit_text(
                "💬 Please send the page numbers or range you want to convert.\n"
                "Examples:\n"
                "• `7`\n"
                "• `3-5`\n"
                "• `1,4,8`\n"
                "• Or type /convert 1-5"
            )
            
    elif state["type"] == "batch":
        files = state["files"]
        loop = asyncio.get_running_loop()
        
        if data == "batch_all":
            status_msg = await query.message.reply_text("⏳ Converting all pages for all PDFs...")
            for f in files:
                await status_msg.edit_text(f"⏳ Converting {f['name']}...")
                pages_count, _ = get_pdf_info(f["path"])
                single_state = {
                    "file_path": f["path"],
                    "filename": f["name"],
                    "pages": pages_count
                }
                await execute_conversion_for_pages(query.message, context, single_state, f"1-{pages_count}")
            await status_msg.edit_text("✅ All PDFs processed!")
            del user_states[user_id]
            
        elif data == "batch_zip":
            status_msg = await query.message.reply_text("⏳ Converting and packing all files into ZIP archives...")
            for f in files:
                await status_msg.edit_text(f"⏳ Converting & packing {f['name']}...")
                pages_count, _ = get_pdf_info(f["path"])
                
                try:
                    images = await loop.run_in_executor(
                        None,
                        convert_pdf_to_images,
                        f["path"],
                        None # all pages
                    )
                    
                    zip_bytes = await loop.run_in_executor(
                        None,
                        create_zip_from_images,
                        images,
                        os.path.splitext(f["name"])[0]
                    )
                    
                    await query.message.reply_document(
                        document=zip_bytes,
                        filename=f"{os.path.splitext(f['name'])[0]}.zip",
                        caption=f"📦 All pages of {f['name']} packed in ZIP"
                    )
                except Exception as ex:
                    await query.message.reply_text(f"❌ Failed to pack {f['name']}: {ex}")
                    
            await status_msg.edit_text("✅ All ZIP archives generated and sent!")
            del user_states[user_id]
            
        elif data == "batch_settings":
            await query.message.reply_text("⚙️ Settings configuration is coming soon!")

async def echo_message(update, context):
    user = update.effective_user
    user_id = user.id
    username = user.username or user.first_name

    if user_id not in ADMIN_IDS:
        print(f"⚠️ Unauthorized access attempt: {username} (ID: {user_id})")
        await update.message.reply_text("❌ You are not authorized to use this bot.")
        return
    await update.message.reply_text(update.message.text)

if __name__ == "__main__":
    application = ApplicationBuilder().token(BOT_TOKEN).build()

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("convert", convert_command))
    
    # Combined filter for all supported media types and text/emojis
    media_filter = (
        filters.PHOTO | 
        filters.VIDEO | 
        filters.AUDIO | 
        filters.Document.ALL | 
        filters.VOICE | 
        filters.VIDEO_NOTE | 
        filters.Sticker.ALL |
        filters.TEXT
    )
    application.add_handler(MessageHandler(media_filter, check_media))
    application.add_handler(CallbackQueryHandler(handle_callback_query))

    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, echo_message))
    
    print("🤖 Bot started...")
    application.run_polling()