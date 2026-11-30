"""WebView2 图形界面（pywebview + HTML/CSS/JS）。"""

__all__ = ["main"]


def main() -> int:
    from .app import main as _main

    return _main()
