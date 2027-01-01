"""协斗返回路线必须明确点离队，不能反复点击弹窗后面的返回按钮。"""
from tasks.DraftDuel.assets import DraftDuelAssets
from tasks.GlobalGame.assets import GlobalGameAssets


def handle_draft_duel_exit(task):
    if task.appear(DraftDuelAssets.I_EXIT):
        return task.appear_then_click(DraftDuelAssets.I_EXIT, interval=1)
    if (task.appear(DraftDuelAssets.I_EXIT_MOMENT) or
            task.appear(DraftDuelAssets.I_EXIT_CANCEL)):
        # 弹窗已打开但“离队”模板漏识别时，按模板位置点击离队按钮，避免一直等待。
        return task.click(DraftDuelAssets.I_EXIT, interval=1)
    return task.appear_then_click(GlobalGameAssets.I_UI_BACK_YELLOW, interval=1)
