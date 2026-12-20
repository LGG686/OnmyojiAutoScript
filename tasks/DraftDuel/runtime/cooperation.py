"""协同对弈：cooperation（kongdr 联合选卡与 3+3 阵容）。"""

import time
import uuid

from module.logger import logger
from tasks.DraftDuel.config import DraftMatchMode
from tasks.DraftDuel.matrix import joint_draft_choices
from tasks.DraftDuel.strategy import CATALOG, Pick, choose_pick, normalize_name, plan_duel_lineup


class DraftDuelCooperationMixin:
    def _publish_draft_abort(self, reason):
        settings = getattr(getattr(self, 'config', None), 'draft_duel', None)
        runtime = getattr(getattr(self, 'config', None), 'cooperation_runtime', None)
        session = getattr(self, '_draft_session', '')
        if not settings or not runtime or not session:
            return
        peer = settings.invite_config.cooperation_script.strip()
        if not peer or settings.draft_duel_config.match_mode == DraftMatchMode.SOLO:
            return
        try:
            runtime.publish_battle_state('DraftDuel', peer, session, {
                'small_game': getattr(self, 'draft_small_game', 0),
                'picks': list(getattr(self, 'draft_selected', ())),
                'rounds': list(getattr(self, 'draft_deployment_rounds', ())),
                'abort_reason': reason,
            })
        except Exception as exc:
            logger.warning(f'DraftDuel cannot publish round abort: {exc}')

    def _peer_team_details(self):
        other = getattr(self, '_draft_peer_offer', None)
        if isinstance(other, dict) and isinstance(other.get('team_details'), list):
            return other['team_details']
        details = getattr(self, '_draft_peer_team_details', None)
        return details if isinstance(details, list) else []

    def _sync_draft_state(self, require_small_game=False, require_auto=False, allow_partial=False) -> bool:
        """复用通用协同数据库，交换备选、面板、选卡与每轮已确认上阵信息。"""
        peer = self.config.draft_duel.invite_config.cooperation_script.strip()
        if not peer or self.config.draft_duel.draft_duel_config.match_mode == DraftMatchMode.SOLO:
            # 显式留空即关闭名单协同，忽略自动接入或上次运行残留的 peer。
            self.draft_peer_picks = ()
            self.draft_peer_rounds = ()
            self._draft_sync_wait_reason = None
            return True
        runtime = getattr(self.config, 'cooperation_runtime', None)
        if runtime is None:
            self._log_sync_wait(f'已配置协同脚本 {peer}，等待协同运行时就绪')
            return False
        if not hasattr(self, '_draft_exchange_since'):
            self._draft_exchange_since = time.time()
        mode = self.config.draft_duel.draft_duel_config.match_mode
        remote = runtime.peer_battle_state('DraftDuel', peer)
        if not getattr(self, '_draft_session', ''):
            if mode == DraftMatchMode.CAPTAIN:
                self._draft_session = uuid.uuid4().hex
            elif remote and remote['updated'] >= self._draft_exchange_since:
                self._draft_session = remote['session']
            else:
                self._log_sync_wait(f'等待队长 {peer} 发布本大轮名单')
                return False
        payload = {
            'small_game': getattr(self, 'draft_small_game', 0),
            'picks': list(self.draft_selected),
            'rounds': list(getattr(self, 'draft_deployment_rounds', ())),
            'auto_ready_after': getattr(self, '_draft_auto_ready_after', None),
            'offer': getattr(self, '_draft_offer', None),
            'pick_decision': getattr(self, '_draft_pick_decision', None),
            'lineup_plan': getattr(self, '_draft_lineup_plan', None),
            'team_details': list(getattr(self, '_draft_team_details', []) or []),
            'draft_rounds': list(getattr(self, '_draft_transcript', {}).values()),
        }
        if payload != getattr(self, '_draft_published_state', None):
            runtime.publish_battle_state('DraftDuel', peer, self._draft_session, payload)
            self._draft_published_state = payload
        if not remote or remote['session'] != self._draft_session:
            self._log_sync_wait(f'等待协同脚本 {peer} 交换同一大轮的五名式神；尚未收到本轮名单')
            return False
        data = remote['payload']
        if data.get('abort_reason'):
            self._leave_draft_team(f"协同方已结束本轮：{data['abort_reason']}", success=False)
            return False
        self._draft_peer_offer = data.get('offer')
        self._draft_peer_decision = data.get('pick_decision')
        self._draft_peer_lineup_plan = data.get('lineup_plan')
        self._draft_peer_transcript = data.get('draft_rounds', [])
        if isinstance(data.get('team_details'), list):
            self._draft_peer_team_details = data['team_details']
        picks = data.get('picks', [])
        rounds = data.get('rounds', [])
        if ((not allow_partial and len(picks) != 5) or len(picks) > 5 or
                len(set(picks)) != len(picks) or any(normalize_name(n) != n for n in picks)):
            self._log_sync_wait(f'协同脚本 {peer} 的五名式神名单不完整或包含未知名称')
            return False
        if (len(rounds) > 3 or any(r.get('name') not in picks or
                                 r.get('round') not in range(1, 4) or r.get('slot') not in range(1, 7)
                                 for r in rounds) or
                [r['round'] for r in rounds] != sorted(set(r['round'] for r in rounds))):
            return False
        self.draft_peer_picks = tuple(picks)
        same_game = data.get('small_game', 0) == getattr(self, 'draft_small_game', 0)
        self.draft_peer_rounds = tuple(rounds) if same_game else ()
        if require_auto:
            finished = getattr(self, 'draft_finished_small_games', 0)
            if (finished < 1 or getattr(self, '_draft_auto_ready_after', None) != finished
                    or type(data.get('auto_ready_after')) is not int
                    or data['auto_ready_after'] != finished):
                self._log_sync_wait(f'等待双方确认 auto_right（已完成{finished}小局）')
                return False
        if require_small_game and not same_game:
            self._log_sync_wait(f'等待协同脚本 {peer} 进入第{getattr(self, "draft_small_game", 0)}小局')
        else:
            if getattr(self, '_draft_sync_wait_reason', None):
                logger.info(f'DraftDuel cooperation roster ready: {peer}')
            self._draft_sync_wait_reason = None
        return same_game if require_small_game else True

    def _decide_joint_selection(self, number, names, other) -> dict:
        own_offers = [name for name in names if name]
        peer_offers = [name for name in other.get('names', []) if name]
        own_team = [name for name in self.draft_selected if name in CATALOG]
        peer_team = [name for name in other.get('picks', []) if name in CATALOG]
        own_details = self._aligned_offer_details(names, self._draft_offer.get('offer_details'))
        peer_details = self._aligned_offer_details(other.get('names', []), other.get('offer_details'))
        own_team_details = self._draft_offer.get('team_details') or self._team_details()
        peer_team_details = other.get('team_details') or []
        use_model = getattr(self.config.draft_duel.draft_duel_config, 'use_trained_model', False)
        own_pick = peer_pick = None
        method = 'matrix_joint'
        score = 0.0
        if use_model:
            own_choice = self._model_pick(
                'captain', own_offers, own_team, peer_team,
                own_details, own_team_details, peer_team_details,
                peer_offers, peer_details,
            )
            peer_choice = self._model_pick(
                'member', peer_offers, peer_team, own_team,
                peer_details, peer_team_details, own_team_details,
                own_offers, own_details,
            )
            if own_choice in own_offers and peer_choice in peer_offers:
                own_pick, peer_pick = own_choice, peer_choice
                method = 'coop_ml_joint'
                logger.info(f'DraftDuel: model joint pick own={own_pick} mate={peer_pick} round={number}')
        if own_pick is None or peer_pick is None:
            try:
                own_pick, peer_pick = joint_draft_choices(
                    own_offers, own_team, peer_offers, peer_team,
                )
                method = 'matrix_joint'
                logger.info(f'DraftDuel: joint draft own={own_pick} mate_expected={peer_pick} '
                            f'mate_offers={peer_offers}')
            except ValueError as exc:
                logger.warning(f'DraftDuel: joint draft fallback to separate picks: {exc}')
                own_ranked = self._rule_pick(own_offers, own_team, mate=peer_team, context=' own')
                peer_ranked = self._rule_pick(peer_offers, peer_team, mate=own_team, context=' mate')
                own_pick, peer_pick = own_ranked[0].name, peer_ranked[0].name
                score = own_ranked[0].score + peer_ranked[0].score
                method = 'matrix_separate'
        return {
            'captain_offer': self._draft_offer,
            'member_offer': other,
            'captain_pick': own_pick,
            'member_pick': peer_pick,
            'score': score,
            'method': method,
            'reasons': [f'kongdr 选卡策略：{method}'],
        }

    def _captain_selection(self, number, names, offer_details=None):
        """队员上报候选与面板；队长联合评估双方候选并下发本轮选卡。"""
        self._draft_offer = {
            'number': number,
            'names': list(names),
            'picks': list(self.draft_selected),
            'offer_details': list(offer_details or []),
            'team_details': list(self._team_details()),
        }
        self._sync_draft_state(allow_partial=True)
        captain = self.config.draft_duel.draft_duel_config.match_mode == DraftMatchMode.CAPTAIN
        if captain:
            other = getattr(self, '_draft_peer_offer', None)
            if (not isinstance(other, dict) or other.get('number') != number or
                    len(other.get('picks', ())) != number - 1 or
                    other.get('picks') != list(getattr(self, 'draft_peer_picks', ())) or
                    not isinstance(other.get('names'), list) or len(other['names']) != 3 or
                    any(n and normalize_name(n) != n for n in other['names'])):
                return None
            previous = getattr(self, '_draft_pick_decision', None)
            if (previous and previous.get('captain_offer') == self._draft_offer and
                    previous.get('member_offer') == other):
                decision = previous
            else:
                decision = self._decide_joint_selection(number, names, other)
                self._draft_pick_decision = decision
                self._save_draft_checkpoint('select')
            self._sync_draft_state(allow_partial=True)
            name = decision['captain_pick']
        else:
            decision = getattr(self, '_draft_peer_decision', None)
            if not isinstance(decision, dict) or decision.get('member_offer') != self._draft_offer:
                return None
            name = decision.get('member_pick')
        if name not in names:
            return None
        reasons = tuple(decision.get('reasons') or ('kongdr 选卡策略',))
        return Pick(name, float(decision.get('score', 0.0)), reasons, ())

    def _valid_duel_plan(self, plan):
        if not isinstance(plan, dict):
            return False
        own, peer = plan.get('captain', []), plan.get('member', [])
        return (len(own) == 3 and len(peer) == 3 and len(set(own)) == 3 and len(set(peer)) == 3 and
                set(own).issubset(set(getattr(self, 'draft_selected', ()))) and
                set(peer).issubset(set(getattr(self, 'draft_peer_picks', ()))))

    def _prepare_captain_lineup(self):
        """首次匹配由队长下发双方三人名单；优先 kongdr 训练模型，失败回退矩阵。"""
        captain = self.config.draft_duel.draft_duel_config.match_mode == DraftMatchMode.CAPTAIN
        if captain:
            plan = getattr(self, '_draft_lineup_plan', None)
            if not plan:
                own, peer = self.draft_selected, self.draft_peer_picks
                if getattr(self.config.draft_duel.draft_duel_config, 'use_trained_model', False):
                    try:
                        from tasks.DraftDuel.runtime.model_policy import recommend_lineup
                        result = recommend_lineup(
                            list(own), list(peer),
                            own_details=self._team_details(),
                            mate_details=self._peer_team_details(),
                        )
                        if self._valid_duel_plan(result):
                            plan = dict(captain=list(result['captain']), member=list(result['member']))
                            logger.info(f'DraftDuel: model lineup {plan}')
                    except Exception as exc:
                        logger.warning(f'DraftDuel: model lineup failed, fallback to strategy: {exc}')
                if not plan:
                    own_plan, peer_plan = plan_duel_lineup(own, peer)
                    plan = dict(captain=list(own_plan), member=list(peer_plan))
                    logger.info(f'DraftDuel: matrix lineup {plan}')
                plan = self._draft_lineup_plan = plan
            self.draft_planned_lineup = tuple(plan['captain'])
            self._sync_draft_state()
        else:
            plan = getattr(self, '_draft_peer_lineup_plan', None)
            if not isinstance(plan, dict):
                return False
            own, peer = plan.get('member', []), plan.get('captain', [])
            if (len(own) != 3 or len(peer) != 3 or len(set(own)) != 3 or len(set(peer)) != 3 or
                    not set(own).issubset(self.draft_selected) or
                    not set(peer).issubset(self.draft_peer_picks)):
                return False
            self._draft_lineup_plan = plan
            self.draft_planned_lineup = tuple(own)
        self._save_draft_checkpoint('rank')
        return True

    def _log_sync_wait(self, reason):
        if getattr(self, '_draft_sync_wait_reason', None) != reason:
            logger.info(f'DraftDuel cooperation waiting: {reason}')
            self._draft_sync_wait_reason = reason