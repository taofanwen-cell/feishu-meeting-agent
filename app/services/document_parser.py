from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from pypdf import PdfReader


SUPPORTED_UPLOADED_FILE_EXTENSIONS = {".pdf", ".docx", ".txt", ".md"}


def extract_text_from_uploaded_file(
    file_name: str,
    file_bytes: bytes,
) -> tuple[str, str]:
    """从上传文件中提取可总结文本。"""

    title = Path(file_name or "未命名文件").name or "未命名文件"
    suffix = Path(title).suffix.lower()

    if suffix == ".pdf":
        text = _extract_pdf_text(file_bytes)
    elif suffix == ".docx":
        text = _extract_docx_text(file_bytes)
    elif suffix in {".txt", ".md"}:
        text = _extract_plain_text(file_bytes)
    else:
        supported = "、".join(sorted(SUPPORTED_UPLOADED_FILE_EXTENSIONS))
        raise RuntimeError(
            f"当前支持手动上传的 {supported} 文件总结，暂不支持 {suffix or '无扩展名'} 文件。"
        )

    normalized_text = _normalize_text(text)
    if not normalized_text:
        raise RuntimeError(f"文件《{title}》里没有提取到可总结的文本内容。")

    return title, normalized_text


def _extract_pdf_text(file_bytes: bytes) -> str:
    """提取 PDF 文本。"""

    try:
        reader = PdfReader(BytesIO(file_bytes))
    except Exception as exc:
        raise RuntimeError(f"PDF 解析失败：{exc}") from exc

    page_texts = []
    for page in reader.pages:
        try:
            page_texts.append(page.extract_text() or "")
        except Exception:
            page_texts.append("")
    return "\n".join(page_texts)


def _extract_docx_text(file_bytes: bytes) -> str:
    """提取 DOCX 文本。"""

    try:
        with ZipFile(BytesIO(file_bytes)) as archive:
            xml_bytes = archive.read("word/document.xml")
    except KeyError as exc:
        raise RuntimeError("DOCX 文件缺少正文结构，无法解析。") from exc
    except BadZipFile as exc:
        raise RuntimeError("上传的 .docx 文件格式异常，无法解析。") from exc
    except Exception as exc:
        raise RuntimeError(f"DOCX 解析失败：{exc}") from exc

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise RuntimeError("DOCX 正文 XML 解析失败。") from exc

    texts = []
    for node in root.iter():
        if node.tag.endswith("}t") and node.text:
            texts.append(node.text)
        elif node.tag.endswith("}p"):
            texts.append("\n")
    return "".join(texts)


def _extract_plain_text(file_bytes: bytes) -> str:
    """提取纯文本文件内容。"""

    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return file_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise RuntimeError("纯文本文件编码无法识别，目前支持 UTF-8 / GB18030。")


def _normalize_text(text: str) -> str:
    """清理提取后的文本噪音。"""

    lines = [line.strip() for line in text.replace("\x00", "").splitlines()]
    meaningful_lines = [line for line in lines if line]
    return "\n".join(meaningful_lines).strip()
