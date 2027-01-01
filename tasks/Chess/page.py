"""百鬼棋局页面定义（chess 分类专属页面，不注册进全局页面）。"""

from tasks.Chess.assets import ChessAssets
from tasks.GameUi.assets import GameUiAssets
from tasks.GameUi.chess_battle import handle_chess_result_page
from tasks.GameUi.default_pages import page_chess
from tasks.GameUi.matcher import all_of, any_of, not_
from tasks.GameUi.page_definition import Page
from tasks.GlobalGame.assets import GlobalGameAssets

# 棋局可能在脚本已判定进入超时后才落到名次结算页。将全部既有结算
# 标志注册为棋局专属页面，仅在 chess 任务作用域内识别，避免在全局抢判其他任务页面。
page_chess_result = Page(
    any_of(
        GameUiAssets.I_CHESS_EXIT_TO_LOBBY,
        GameUiAssets.I_CHESS_EXIT_TO_LOBBY_2,
        ChessAssets.I_SHARE,
        GameUiAssets.I_CHECK_CHESS_RANK,
        GameUiAssets.I_CHESS_RANK_GOTO_LOBBY,
        all_of(GlobalGameAssets.I_UI_REWARD, not_(GameUiAssets.I_CHECK_FRIENDS)),
    ),
    priority=96,
)
page_chess_result.connect(
    page_chess,
    handle_chess_result_page,
    key="page_chess_result->page_chess",
)
