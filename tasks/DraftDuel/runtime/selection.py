"""协同对弈：selection（kongdr 策略 + 训练模型）。"""

import re
import time

from module.logger import logger
from tasks.DraftDuel.config import DraftMatchMode
from tasks.DraftDuel.matrix import joint_draft_choices
from tasks.DraftDuel.runtime.panel_reader import (
    format_card_panel,
    is_panel_expanded,
    read_offer_panels,
)
from tasks.DraftDuel.strategy import CATALOG, Pick, choose_pick, normalize_name, rank_picks


class DraftDuelSelectionMixin:
    def _load_ocr_client(self):
        """复用 self 仓库已有的 OAS OCR 服务，不额外加载任务私有模型。"""
        client = getattr(self, '_draft_ocr_client', None)
        if client is not None:
            return client
        try:
            from module.ocr.models import get_ocr_model
            client = get_ocr_model('ch')
            logger.info('DraftDuel: using OAS shared OCR service')
        except Exception as e:
            logger.warning(f'DraftDuel: OAS OCR unavailable: {e}')
            client = False
        self._draft_ocr_client = client
        return client

    def _ocr_crop(self, crop) -> tuple[str, float]:
        """对任意裁剪区域调用 OAS 共享 OCR，返回 (text, score)。"""
        client = self._load_ocr_client()
        if client and crop is not None and crop.size > 0:
            try:
                text, score = client.ocr_single_line(crop)
                return str(text or '').strip(), float(score)
            except Exception as e:
                logger.warning(f'DraftDuel: OCR crop failed: {e}')
        return '', 0.0

    def _ensure_offer_panels(self, number, names):
        """展开三卡八维面板并识别面板与御魂；每轮只识别一次。"""
        cached = getattr(self, '_draft_offer_details', None)
        if getattr(self, '_draft_panel_round', None) == number and cached:
            return cached
        try:
            expanded = is_panel_expanded(self.device.image, self._ocr_crop)
            if not expanded:
                for toggle in (self.C_PANEL_TOGGLE_1, self.C_PANEL_TOGGLE_2, self.C_PANEL_TOGGLE_3):
                    self.click(toggle, interval=0.4)
                    time.sleep(0.35)
                    self.screenshot()
                    if is_panel_expanded(self.device.image, self._ocr_crop):
                        expanded = True
                        break
            if not expanded:
                logger.warning(f'DraftDuel: pick {number} failed to expand offer panels')
                return []
            details = read_offer_panels(self.device.image, self._ocr_crop, names=names)
            self._draft_offer_details = details
            self._draft_panel_round = number
            for card in details:
                logger.info(f'DraftDuel: pick {number} slot {card["slot"] + 1} panel: {format_card_panel(card)}')
            return details
        except Exception as exc:
            logger.warning(f'DraftDuel: pick {number} offer panel read failed: {exc}')
            return []

    def _selection_cooperation_enabled(self):
        settings = getattr(getattr(self, 'config', None), 'draft_duel', None)
        return bool(settings and settings.draft_duel_config.match_mode != DraftMatchMode.SOLO and
                    settings.invite_config.cooperation_script.strip())

    @staticmethod
    def _parse_select_number(text):
        text = re.sub(r'\s+', '', text or '')
        match = re.search(r'请选择第([1-5一二三四五])名(?:角色|式神)', text)
        if not match:
            return None
        return dict(zip('12345一二三四五', (1, 2, 3, 4, 5) * 2))[match[1]]

    def _log_selection_wait(self, reason):
        """等待原因变化时记录一次，避免静默等待和逐帧刷屏。"""
        if getattr(self, '_draft_selection_wait_reason', None) != reason:
            logger.info(f'DraftDuel selection waiting: {reason}')
            self._draft_selection_wait_reason = reason

    def _normalize_selection_candidates(self, number, raw_names):
        """同一轮同一位置连续两帧未知后，才允许排除该候选。"""
        if getattr(self, '_draft_candidate_round', None) != number:
            self._draft_candidate_round = number
            self._draft_candidate_unknown_counts = [0, 0, 0]
        names = [normalize_name(name) for name in raw_names]
        counts = self._draft_candidate_unknown_counts
        for index, name in enumerate(names):
            counts[index] = 0 if name else counts[index] + 1
        ready = all(name or counts[index] >= 2 for index, name in enumerate(names))
        return names, ready

    def _team_details(self):
        details = getattr(self, '_draft_team_details', None)
        if not isinstance(details, list):
            details = []
        while len(details) < len(getattr(self, 'draft_selected', ())):
            details.append(None)
        self._draft_team_details = details
        return details

    def _confirm_selected_pick(self, name):
        self.draft_selected.append(name)
        self._team_details().append(
            dict(self._draft_pending_detail) if isinstance(getattr(self, '_draft_pending_detail', None), dict) else None
        )
        self._draft_pending_detail = None

    def _model_pick(self, role, offers, team, mate, offer_details, own_details,
                    mate_details=None, mate_offers=None, mate_offer_details=None):
        if not getattr(self.config.draft_duel.draft_duel_config, 'use_trained_model', False):
            return None
        try:
            from tasks.DraftDuel.runtime.model_policy import recommend_pick
            selected = recommend_pick(
                role, offers, team, mate,
                offer_details=offer_details,
                own_details=own_details,
                mate_details=mate_details,
                mate_offers=mate_offers,
                mate_offer_details=mate_offer_details,
            )
            if selected in offers:
                logger.info(f'DraftDuel: model selected {selected}, role={role}')
                return selected
            if selected is not None:
                logger.warning(f'DraftDuel: model selected unknown card {selected}, fallback to strategy')
            else:
                logger.warning('DraftDuel: model unavailable, fallback to strategy')
        except Exception as exc:
            logger.warning(f'DraftDuel: model pick failed, fallback to strategy: {exc}')
        return None

    def _rule_pick(self, offers, team, mate=(), context=''):
        ranked = rank_picks(offers, team, mate=mate, team_size=5)
        logger.info(f'DraftDuel: matrix context{context} own={list(team)} mate={list(mate) or "unknown"}')
        for candidate in ranked:
            parts = ' '.join(f'{label}{value:+.1f}' for label, value in candidate.score_parts)
            logger.info(
                f'DraftDuel: matrix candidate {candidate.name} total={candidate.score:.1f} '
                f'{parts} lineup={candidate.lineup} reasons={candidate.reasons}'
            )
        return ranked

    @staticmethod
    def _aligned_offer_details(names, details):
        """把三槽面板结果按已识别候选顺序对齐，供模型逐候选使用。"""
        if not isinstance(details, list) or not details:
            return []
        aligned = []
        for index, name in enumerate(names):
            if not name:
                continue
            card = details[index] if index < len(details) and isinstance(details[index], dict) else None
            if card is not None:
                card = dict(card)
                card['name'] = name
            aligned.append(card)
        return aligned

    def _solo_pick(self, names, details):
        offers = [name for name in names if name]
        team = [name for name in self.draft_selected if name in CATALOG]
        if not offers:
            raise ValueError('没有可识别的候选式神')
        role = 'member' if self.config.draft_duel.draft_duel_config.match_mode == DraftMatchMode.MEMBER else 'captain'
        aligned_details = self._aligned_offer_details(names, details)
        selected = self._model_pick(
            role, offers, team, (), aligned_details, self._team_details(),
        )
        if selected in names:
            return Pick(selected, 0.0, ('coop_ml 训练模型推荐',), ())
        ranked = self._rule_pick(offers, team, context=' solo')
        decision = ranked[0]
        logger.info(
            f'DraftDuel: strategy {decision.name} score={decision.score:.1f} '
            f'reasons={decision.reasons} souls={decision.suggested_souls}'
        )
        return decision

    def _select_shikigami(self) -> bool:
        """按轮次选人，空位消失确认成功；仅进入等待匹配，不接入战斗。"""
        if not hasattr(self, 'draft_selected'):
            self.draft_selected = []
        self._team_details()
        confirmed = set(range(1, len(self.draft_selected) + 1))
        saved = getattr(self, '_draft_selection_pending', None)
        pending = (saved[0], saved[1], getattr(self, f'I_SELECT_{saved[2]}')) if saved else None
        absent_frames = 0
        last_click = 0
        self._draft_candidate_round = None
        deadline = time.monotonic() + 600
        while True:
            self.device.stuck_record_clear()
            self.screenshot()
            self._observe_duel_lobby()
            cooperating = self._selection_cooperation_enabled()
            if cooperating:
                self._sync_draft_state(allow_partial=True)
                if (self.config.draft_duel.draft_duel_config.match_mode == DraftMatchMode.MEMBER and
                        self.appear(self.I_LEADER_EXIT)):
                    self._leave_draft_team('队长已离队', success=False)
                    return False
            self._save_draft_checkpoint('select')
            if self._is_draft_rank_page():
                # 最后一选可能直接切页，来不及在选人页观察两帧空位消失。
                # 明确进入等待匹配且本轮空位消失时，补记已点击的候选。
                if pending:
                    round_number, name, _ = pending
                    if not self.appear(getattr(self, f'I_SELECT_NONE_{round_number}')):
                        confirmed.add(round_number)
                        self._confirm_selected_pick(name)
                        self._draft_selection_pending = None
                        self._save_draft_checkpoint('rank')
                        logger.info(f'DraftDuel pick {round_number} confirmed on rank page: {name}')
                logger.info('DraftDuel entered post_draft_rank')
                return True
            if time.monotonic() >= deadline:
                logger.warning('DraftDuel selection made no progress for 600s')
                return False
            if not self._is_draft_selection_page():
                self._draft_candidate_round = None
                self._log_selection_wait('未识别到选人阶段标志或备用选择按钮')
                time.sleep(0.3)
                continue
            raw_number = self.O_SELECT_NUMBER.ocr(self.device.image)
            number = self._parse_select_number(raw_number)
            if pending:
                round_number, name, button = pending
                empty = getattr(self, f'I_SELECT_NONE_{round_number}')
                if not self.appear(empty):
                    absent_frames += 1
                    if absent_frames >= 2:
                        confirmed.add(round_number)
                        self._confirm_selected_pick(name)
                        logger.info(f'DraftDuel pick {round_number} confirmed: {name}')
                        pending = None
                        self._draft_selection_pending = None
                        self._save_draft_checkpoint('select')
                        deadline = time.monotonic() + 600
                else:
                    absent_frames = 0
                    if number == round_number and time.monotonic() - last_click >= 2:
                        if self.appear_then_click(button, interval=1):
                            last_click = time.monotonic()
                time.sleep(0.3)
                continue
            if number is None or number in confirmed:
                self._draft_candidate_round = None
                self._log_selection_wait(f'轮次文字={raw_number!r}，解析结果={number}，已选轮次={sorted(confirmed)}')
                time.sleep(0.3)
                continue
            if number != len(self.draft_selected) + 1:
                self._draft_candidate_round = None
                self._log_selection_wait(f'识别到第{number}名，记录中已选{len(self.draft_selected)}名，等待轮次一致')
                # 不跳轮记录，确保五个名字与头像位置始终一一对应。
                time.sleep(0.3)
                continue
            # 必须先看到本轮空位，避免队友等待期间误点旧候选。
            if not self.appear(getattr(self, f'I_SELECT_NONE_{number}')):
                self._draft_candidate_round = None
                self._log_selection_wait(f'第{number}名空位 select_none_{number} 未识别')
                time.sleep(0.3)
                continue
            raw_names = [getattr(self, f'O_SHIKIGAMI_NAME_{i}').ocr(self.device.image) for i in range(1, 4)]
            names, ready = self._normalize_selection_candidates(number, raw_names)
            if not ready or not any(names):
                self._log_selection_wait(f'候选 OCR={raw_names!r}，归一化={names!r}，'
                                         f'连续未知次数={self._draft_candidate_unknown_counts}')
                time.sleep(0.3)
                continue
            if not all(names):
                logger.info(f'DraftDuel exclude twice-unrecognized candidates: '
                            f'OCR={raw_names!r}, normalized={names!r}')
            details = self._ensure_offer_panels(number, names) if self._load_ocr_client() else []
            self._draft_offer_details = details
            self._draft_panel_round = number if details else getattr(self, '_draft_panel_round', None)
            try:
                if cooperating:
                    pick = self._captain_selection(number, names, offer_details=details)
                    if pick is None:
                        self._log_selection_wait('等待双方本轮候选及队长选卡指令')
                        time.sleep(0.3)
                        continue
                else:
                    pick = self._solo_pick(names, details)
            except ValueError as exc:
                logger.warning(f'DraftDuel candidates cannot be selected: {exc}')
                time.sleep(0.3)
                continue
            slot = names.index(pick.name) + 1
            button = getattr(self, f'I_SELECT_{slot}')
            logger.info(f'DraftDuel pick {number}: {names} -> {pick.name}, score={pick.score}')
            logger.info(f'DraftDuel pick reasons: {"; ".join(pick.reasons)}')
            if self.appear_then_click(button, interval=1):
                self._draft_selection_wait_reason = None
                pending = (number, pick.name, button)
                self._draft_selection_pending = (number, pick.name, slot)
                chosen_detail = next((dict(card) for card in details if card.get('slot') == slot - 1), None)
                if chosen_detail is not None:
                    chosen_detail['name'] = pick.name
                self._draft_pending_detail = chosen_detail
                # 记下这一轮的三选一，供真实对局训练使用（重试会覆盖同一轮，不会重复）
                if not hasattr(self, '_draft_transcript'):
                    self._draft_transcript = {}
                self._draft_transcript[number] = {
                    'round': number,
                    'offers': list(names),
                    'raw_offers': list(raw_names),
                    'pick': pick.name,
                    'pick_slot': slot,
                    'team': list(self.draft_selected),
                }
                if details:
                    self._draft_transcript[number]['offer_details'] = details
                self._save_draft_checkpoint('select')
                absent_frames = 0
                last_click = time.monotonic()
            time.sleep(0.3)