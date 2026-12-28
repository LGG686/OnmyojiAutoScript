"""协同对弈：round_state。"""

import time
from module.logger import logger
from tasks.GameUi.assets import GameUiAssets


class DraftDuelRoundStateMixin:
    def _is_draft_selection_page(self):
        """顶部阶段文字被遮挡时，用至少两个独立的选择按钮确认选人页。"""
        if self.appear(self.I_POST_DRAFT_SELECT):
            return True
        return sum(bool(self.appear(rule)) for rule in (
            self.I_SELECT_1, self.I_SELECT_2, self.I_SELECT_3)) >= 2

    def _is_draft_rank_page(self):
        """等待匹配备用识别：自动上阵状态与队长/队员开始按钮同时可见。"""
        if self.appear(self.I_POST_DRAFT_RANK):
            return True
        if not any(self.appear(rule) for rule in (self.I_AUTO_DOWN, self.I_AUTO_RIGHT)):
            return False
        if self.appear(self.I_POST_DRAFT_FIGHT) or self.appear(self.I_WAIT_FIGHT_LOBBY):
            return False
        return any(self.appear(rule) for rule in (
            self.I_LOBBY_BATTLE, self.I_LOBBY_TEAMMATE_WAIT))

    def _initialize_duel_state(self):
        """初始化内存容器；初始化本身不代表观察到新一轮。"""
        self.draft_heads = ()
        self.draft_named_heads = ()
        self.draft_hand_templates = ()
        self._draft_hand_capture_clock = None
        self._draft_hand_capture_prev = None
        self.draft_planned_lineup = ()
        self.draft_selected = []
        self._draft_transcript = {}
        self._draft_team_details = []
        self._draft_offer_details = []
        self._draft_panel_round = None
        self._draft_pending_detail = None
        self._draft_theoretical_lineup = ()
        self._draft_deployment_overrides = {}
        self._draft_peer_transcript = []
        self.draft_fielded = ()
        self.draft_deployment_rounds = []
        self.draft_peer_picks = ()
        self.draft_peer_rounds = ()
        self._draft_session = ''
        self._draft_published_state = None
        self._draft_offer = None
        self._draft_pick_decision = None
        self._draft_lineup_plan = None
        self._draft_peer_offer = None
        self._draft_peer_team_details = []
        self._draft_peer_decision = None
        self._draft_peer_lineup_plan = None
        self._draft_exchange_since = time.time()
        self._draft_auto_ready_after = None
        self.draft_finished_small_games = 0
        self.draft_small_game = 0
        self._draft_matching_bout_active = False
        self._draft_round_had_battle = False
        self._draft_battle_seen = False
        self._draft_clock_candidate = None
        self._draft_deploy_clock_wall = None
        self._draft_end_recorded = False
        self._draft_deployment_state = None
        self._draft_match_state = None
        self._draft_selection_pending = None
        self.draft_unresolved_slots = []
        self._draft_small_game_result = None
        self._initialize_round_statistics()

    def _observe_duel_lobby(self) -> bool:
        """只有重新进入组队大厅，才开启新大轮；连续大厅截图只计一次。

        Returns:
            本次是否开启新大轮。
        """
        in_lobby = bool(self.appear(self.I_WAIT_FIGHT_LOBBY))
        new_round = False
        if in_lobby and not getattr(self, '_draft_wait_lobby_seen', False):
            self._draft_wait_lobby_seen = True
            if getattr(self, '_draft_round_had_battle', False):
                self._finalize_round_stats(completed=True, reason='返回wait_fight_lobby')
                self.draft_completed_rounds = getattr(self, 'draft_completed_rounds', 0) + 1
                self._draft_round_had_battle = False
                target = self.config.draft_duel.draft_duel_config.round_count
                logger.info(f'DraftDuel completed big rounds: {self.draft_completed_rounds}/{target}')
                if self.draft_completed_rounds >= target:
                    self._leave_draft_team(f'已完成{self.draft_completed_rounds}大轮协斗')
                    return False
                self._dismiss_round_report()
            self._initialize_duel_state()
            self.draft_big_round = getattr(self, 'draft_big_round', 0) + 1
            new_round = True
            logger.info(f'DraftDuel new big round: {self.draft_big_round}')
        if in_lobby:
            self._draft_wait_lobby_seen = True
        elif getattr(self, '_draft_wait_lobby_seen', False) and (
                self._is_draft_selection_page() or self._is_draft_rank_page()
                or any(self.appear(rule) for rule in (
                    self.I_POST_DRAFT_FIGHT, self.I_FIGHT_WAIT, GameUiAssets.I_CHECK_TOWN))):
            # 邀请面板或单帧漏识别不算离开大厅，避免重新看到大厅时误清本轮。
            self._draft_wait_lobby_seen = False
        return new_round

    def _dismiss_round_report(self) -> bool:
        """番胜浮窗与奖励浮窗都浮在大厅上，两者都不在了才算回到干净的组队大厅。

        退出条件是：大厅标志 I_WAIT_FIGHT_LOBBY 出现，同时番胜扇面 I_WIN_FAN 与
        奖励浮窗 I_UI_AWARD 都没出现。番胜卷轴用扇面上沿的金红交界处判定，位置不随番胜数字变化。
        浮窗比大厅晚一步淡入，所以每轮先等 2 秒再判断，否则会看到干净大厅就直接收工。
        """
        for _ in range(6):
            time.sleep(2)
            self.screenshot()
            if self.appear(self.I_WIN_FAN):
                self.click(self.C_ROUND_REPORT_BLANK, interval=1)
                continue
            if self.appear_then_click(self.I_UI_AWARD, interval=1):
                continue
            # 扇面与奖励浮窗都不在，此时才把大厅标志当作真正的组队大厅。
            if (not self.appear(self.I_WIN_FAN)
                    and not self.appear(self.I_UI_AWARD)
                    and self.appear(self.I_WAIT_FIGHT_LOBBY)):
                return True
            self.click(self.C_ROUND_REPORT_BLANK, interval=1)
        logger.warning('DraftDuel round report still covers the lobby')
        return False

    def _begin_small_game(self):
        """post_draft_rank 发起的小局；取消匹配重试不增加小局次数。"""
        if not getattr(self, '_draft_matching_bout_active', False):
            self._draft_battle_seen = False
            self._draft_end_recorded = False
            self._draft_small_game_result = None
            self.draft_small_game = getattr(self, 'draft_small_game', 0) + 1
            self._draft_matching_bout_active = True
            # 首局确定的阵容会被后续自动上阵复用，保留实际名单用于胜负加权。
            if self.draft_small_game == 1:
                self.draft_fielded = ()
                self.draft_deployment_rounds = []
                self.draft_peer_rounds = ()
                self.draft_unresolved_slots = []
            self._draft_deployment_state = None
            logger.info(f'DraftDuel small game {self.draft_small_game} in current big round')
