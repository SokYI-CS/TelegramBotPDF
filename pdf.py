import os
import re
import tempfile
import zipfile
import io
import asyncio
from typing import List, Dict, Tuple, Optional
from PIL import Image
from pdf2image import convert_from_path, pdfinfo_from_path

# Path to poppler binary folder. Can be configured in environment or left None if in PATH.
POPPLER_PATH = os.getenv("POPPLER_PATH", None)

# Threshold definitions
LARGE_PDF_PAGES = 50
LARGE_PDF_SIZE_MB = 15

# Simple memory/in-memory database to keep track of user PDF conversion state
# Key: user_id (int)
# Value: dict of conversion state
user_states: Dict[int, dict] = {}

# Dictionary to collect multi-file batch uploads
# Key: user_id
# Value: dict containing list of file paths/details and timer task
batch_states: Dict[int, dict] = {}

def parse_page_range(range_str: str, max_pages: int) -> List[int]:
    """
    Parses strings like:
    "1" -> [1]
    "3-5" -> [3, 4, 5]
    "1,4,8" -> [1, 4, 8]
    "1-3,5,8-10" -> [1, 2, 3, 5, 8, 9, 10]
    
    Returns 1-based page indices within the range [1, max_pages].
    """
    pages = set()
    # Remove any whitespaces
    clean_str = re.sub(r'\s+', '', range_str)
    parts = clean_str.split(',')
    
    for part in parts:
        if not part:
            continue
        if '-' in part:
            match = re.match(r'^(\d+)-(\d+)$', part)
            if match:
                start = int(match.group(1))
                end = int(match.group(2))
                # Normalize ranges
                if start > end:
                    start, end = end, start
                for p in range(start, end + 1):
                    if 1 <= p <= max_pages:
                        pages.add(p)
        else:
            if part.isdigit():
                p = int(part)
                if 1 <= p <= max_pages:
                    pages.add(p)
                    
    return sorted(list(pages))

def get_pdf_info(file_path: str) -> Tuple[int, int]:
    """
    Returns (page_count, size_in_bytes) of a PDF file.
    """
    size = os.path.getsize(file_path)
    try:
        info = pdfinfo_from_path(file_path, poppler_path=POPPLER_PATH)
        pages = int(info.get("Pages", 0))
    except Exception:
        # Fallback page counting using pdf2image (failsafe option if info fails)
        try:
            pages = len(convert_from_path(file_path, first_page=1, last_page=1, poppler_path=POPPLER_PATH))
        except Exception:
            pages = 0
    return pages, size

def convert_pdf_to_images(
    file_path: str,
    page_numbers: Optional[List[int]] = None,
    dpi: int = 150
) -> List[Tuple[int, bytes]]:
    """
    Converts a PDF to a list of (page_num, image_bytes) for the given page numbers.
    If page_numbers is None, converts all pages.
    """
    results = []
    
    if page_numbers is None:
        # Get total pages
        pages_count, _ = get_pdf_info(file_path)
        page_numbers = list(range(1, pages_count + 1))
        
    if not page_numbers:
        return results

    # Convert pages
    # To save memory and process large files, we can convert page by page or in chunks
    for page_num in page_numbers:
        try:
            images = convert_from_path(
                file_path,
                dpi=dpi,
                first_page=page_num,
                last_page=page_num,
                poppler_path=POPPLER_PATH
            )
            if images:
                img_byte_arr = io.BytesIO()
                images[0].save(img_byte_arr, format='JPEG', quality=85)
                results.append((page_num, img_byte_arr.getvalue()))
        except Exception as e:
            print(f"Error converting page {page_num} of {file_path}: {e}")
            
    return results

def create_zip_from_images(images: List[Tuple[int, bytes]], filename_prefix: str) -> bytes:
    """
    Creates a zip archive in memory containing all converted page images.
    """
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
        for page_num, img_bytes in images:
            img_filename = f"{filename_prefix}_page_{page_num}.jpg"
            zip_file.writestr(img_filename, img_bytes)
    return zip_buffer.getvalue()
