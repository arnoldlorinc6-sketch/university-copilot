"""Formatted agent replies, with literal user text and no resource loading."""
from PySide6.QtGui import QFont, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextDocument
from PySide6.QtWidgets import QTextBrowser


class PlanningChat(QTextBrowser):
    def __init__(self):
        super().__init__()
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)

    def loadResource(self, resource_type, name):
        # Replies need text formatting, not network requests or local-file images.
        return None

    def append_message(self, who, message):
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertBlock(QTextBlockFormat(), QTextCharFormat())
        cursor.insertBlock(QTextBlockFormat(), QTextCharFormat())
        heading = QTextCharFormat()
        heading.setFontWeight(QFont.Weight.Bold)
        cursor.insertText(who, heading)
        cursor.insertBlock(QTextBlockFormat(), QTextCharFormat())
        cursor.setCharFormat(QTextCharFormat())
        if who == 'Companion':
            cursor.insertMarkdown(message, QTextDocument.MarkdownFeature.MarkdownDialectGitHub |
                                  QTextDocument.MarkdownFeature.MarkdownNoHTML)
        else:
            cursor.insertText(message)
        self.setTextCursor(cursor)
        self.ensureCursorVisible()
