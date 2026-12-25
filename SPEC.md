# JokerMind 重构规格 v1.0

双方已确认冻结。后续接口变更须单独审议，实验分支不修改基线。保留旧项目、模型、存档和基线。

**唯一主要指标**为固定解锁条件、指定牌组与注数下，仅使用玩家可见信息的独立种子整局通关率。以引擎首次判胜为准，默认目标为 Ante 8 Boss。起步用红牌组、白注、全解锁，最终单独验收金注。公开测试协议、局数、胜负、截断、拒绝、耗时与 Wilson 95% 区间。实过、跳过、最高 Ante 分开报告。

## 1　引擎边界

锁定 Jackdaw 1.3.0，源码提交 `8a26e59a9675eb4bb63a3ae94ca9cf43f1e6e975`。下文路径均相对 [本地源码](logs/repro93/jackdaw-balatro-dev/)。仅复用原生引擎结算。DirectAdapter 做单环境对照，BalatroGymnasiumEnv.step_factored 做动作基准，LiveAdapter 做实机锁步并记录差异。默认 BalatroVectorEnv.step 接受动作表索引，未经完整动作覆盖验证不得作为唯一训练通路。

环境私有域持有真实 Game、种子、RNG、牌库顺序与实机影子。策略域只接收公开视图、公开动作历史及独立规划随机流。禁止把私有域派生的预览、排序、隐藏属性、内部 ID 或未审计的精确掩码送入候选或网络。执行器校验真实合法性，拒绝要记录，禁止反复试探隐藏状态。

### 1.1　公开状态

- 每局 reset。以公开视图第一次调用 ViewTracker.update(view)，每个已执行原子动作调用 tracker.step(action)，再以新视图 update。若使用 env.view_game() 的内置追踪，不再手工重复推进。tracker.step 可能忽略在替代状态中无法执行的动作，下一次以公开视图校正。
- 未见盖牌保留位置与公开的 id、shape、sellable、shaking、forced 等，隐藏字段为 null。已被塔罗翻看而仍在手中的牌可能 face_down 为真且身份已公开。石头牌空点数不能据此判为盖牌。ID 只作跟踪和执行映射。
- 从 view["deck"] 中 remaining 为真的项聚合点数、花色、增强等公开统计。未知项单列。这个集合可能包括手中或弃牌区的未见盖牌。另读 deck_size，不用计数差反推隐藏身份。Wrapper 每次从视图聚合，无须自行维护第二份牌库扣减账。
- Game.from_player_view 重建时使用满足可见约束的替代牌和独立 RNG。fill 可按公开 ID 指定合法假设。ViewTracker 维护历史与影子，不直接返回统计直方图。替代身份不可作为观测真值。
- 每步一次基础重建是优化目标。采样必须有不同随机流，直接克隆同一实例会重放同一结果。按公开步号、候选子集稳定哈希、样本号派生规划种子，禁止使用真实对局种子或其编码。M2 检查四条规划流的种子、初态各异且可重放，真实 RNG 字节不变。固定错印或幸运牌测试夹具应展示非零方差，不能用任意四次同分判定流重复。需要时对同一公开视图和规划历史使用不同 seed 或合法 fill 重建，计入耗时。未经验证的替代牌分布只称情景估计。

依据见 `jackdaw/core/game.py:109,477`、`jackdaw/core/tracker.py:59`、`docs/api.md:269–347`、`crates/jackdaw-env/src/observation.rs:12–41`。

### 1.2　算分与副作用

Game.preview_play 在副本上执行 PlayHand，返回 Score。默认沿用副本的 RNG，不推进原局 RNG，仍可预知真实结果，故只允许在规划域使用。

| 字段 | 协议 |
|---|---|
| hand_type、debuffed | 牌型、是否被 Boss 判无分 |
| chips、mult、total | 筹码、倍率、最终得分。所有过线判断使用 total 与剩余目标 |
| dollars | 本手计分期间支付的金额。完整净现金变化另取前后差 |

需要副作用时在规划副本开启 record_scoring，执行同一套重排和 PlayHand，保留 last_score、last_play 与前后状态。用 destroyed 事件核对销毁，区分玻璃碎裂与其他销毁。按同一分支稳定身份对比消耗牌、新增或移除实体、小丑 ability、手牌等级及现金。金钱按计分、回合结束、兑现分账，禁止重复计入。一次完整分支执行也占一次预览预算。

low 将概率判定设为最大可取随机值，必触发项仍触发。high 取零。错印取 0 或 23，幸运牌、血石、太空小丑走相应判定，全六骰子令血石必触发时两端均为 ×1.5。随机选卡、包、版本等仍可使用 RNG。分数界不保证后续局面或经济界。

- 分开存储 score_low、score_high、floor_certified、ceiling_certified、exp_score、sample_max、p_lethal、样本数与缺失标志。仅对当前动作、顺序和公开历史已覆盖所有相关不确定性的已验证规则给出界。未知盖牌、小丑、计数器或未覆盖交互影响得分时撤销证书。下界有效也未必可达，不声称精确最小值。
- 两端均有证且相等时只短路分数。经济、成长和碎裂仍可能随机。抽样最大值不能充当上界。保底过关要求认证下界 ≥ 剩余分数，保证不斩杀要求认证上界 < 剩余分数。缺证只给估计，禁止硬干预。

依据见 `jackdaw/core/views.py:113`、`jackdaw/core/game.py:434–517`、`crates/jackdaw-core/src/rng.rs:743–762`、`tests/test_core_analysis.py:72–193`。

## 2　动作协议

FactoredAction(action_type, card_target=None, entity_target=None)。一律按关键字传目标。下表为可能动作，具体可用性随当前掩码、资金、容量、强制牌及免费移动上限变化。

所有非终局阶段共有 9 SellJoker、10 SellConsumable、11 UseConsumable、15 SwapJokersLeft、16 SwapJokersRight。

| 原生阶段 | 额外动作 | 决策归属 |
|---|---|---|
| BLIND_SELECT | 2 SelectBlind、3 SkipBlind、21 RerollBoss | 战略 |
| SELECTING_HAND | 0 PlayHand、1 Discard、17 SwapHandLeft、18 SwapHandRight、19 SortHandRank、20 SortHandSuit | 战术 |
| ROUND_EVAL | 4 CashOut | Wrapper 自动兑现 |
| SHOP | 5 Reroll、6 NextRound、8 BuyCard、12 RedeemVoucher、13 OpenBooster、22 BuyAndUse | 战略 |
| PACK_OPENING | 7 SkipPack、14 PickPackCard、17 SwapHandLeft、18 SwapHandRight | 战略 |
| GAME_OVER | 无 | 终止 |

ROUND_EVAL 原生仍有共有动作，v1.0 固定选择 CashOut，按返回状态继续，不强行跳到商店。战术保留 9–11、19–20，只有 15–18 由执行器专管。按目标从左到右将对应公开实体冒泡到位，分别生成小丑与手牌的最短相邻交换序列。固定牌不可跨越。自动兑现与交换逐次 step_factored，计入环境步，不入 PPO 缓冲，奖励和终止事件归属本次策略决策。

实体索引均从 0 到对应当前区域长度减 1。8/22 用商店商品，9/15/16 用小丑，10/11 用消耗牌，12 用优惠券，13 用补充包，14 用包内牌，17/18 用手牌。其余不传实体。底层 entity_target 为 u32。card_target 为手牌索引元组，底层最多 16 个 u8 索引，出弃牌实际为 1–5 个，严格递增且满足强制选择。11/14 按目标规则选牌。22 在 Gym 类型表仅为实体，底层转换另支持 targets，不假定 Gym 支持显式选牌。None 与空元组不可随意互换。

无整列 REORDER 指令。对 BalatroGymnasiumEnv 使用以下相邻交换格式，i 为正在移动的牌当前下标。

| 操作 | 调用 |
|---|---|
| 小丑左移 | `env.step_factored(FactoredAction(action_type=15, entity_target=i))` |
| 小丑右移 | `env.step_factored(FactoredAction(action_type=16, entity_target=i))` |
| 手牌左移 | `env.step_factored(FactoredAction(action_type=17, entity_target=i))` |
| 手牌右移 | `env.step_factored(FactoredAction(action_type=18, entity_target=i))` |

左移 i ≥ 1，右移 i ≤ n−2。交换双方均不得为固定小丑。每步检查 offers 和新视图，重排后按公开身份重算出牌索引。动作表每类组合预算 200，总预算 500。step_factored 可执行表外但 offers 接受的动作。可执行但被判零分的牌保留。重排不单独产生 PPO 决策。

依据见 `jackdaw/env/game_spec.py:21`、`jackdaw/env/action_space.py:66`、`crates/jackdaw-env/src/mask.rs:179–312`、`action.rs:149–212,322–350`、`gym.rs:33–35,290–316`、`jackdaw/env/gymnasium_wrapper.py:466`。

## 3　候选与预算

结构预筛 最多 16 个子集，输出至多 8 个去重候选，合法项不足时掩码补齐。扩到 12、CUSTOM_PLAY、全自由策略列为对照。候选覆盖 MAX_FLOOR、MAX_EXP、MAX_ECON、MAX_SCALE_HOLD、SAFE_FARM、不同牌型及特殊机制、伪弃牌。经济、成长、留手分别编码。规范排序仅用于生成起点，保留原顺序并尝试局部交换。组合相同但顺序或后果不同的动作不能按集合合并。预览和执行绑定同一可行排列。

每个 SELECTING_HAND 决策共用 BudgetTracker(limit=48)。先扣费再结算。结构预筛免费，依次最多 16 次 low、6 次决赛 high、6 次按需成长/生成/碎裂差分、12 次 MC（仅 low ≠ high 的决赛项，每项 3–4 次）、8 次剩余预算内局部精修。预览和差分初始等权，M2 实测后较慢差分按倍率加权。预算不足立即停，缺失显式编码，未重新核验的排列不得沿用旧证书。训练评测同预算。

is_bounds_exact 要求相关出牌和计分留手均为明牌且上下界均获认证。SAFE_FARM 还要求剩余手数 > 1 且 high.total 严格低于剩余分。影响计分的盖牌同时关闭控分认证和硬斩杀。

## 4　模型与训练

两套独立 Pre-Norm Entity Transformer。Small 为 128 维、3 层、4 头、FFN 512。Base 256 维、4 层、8 头为后续对照。编码全局、实体语义、动态属性、位置、公开牌库、盲注和剩余资源。候选指针读取所选牌聚合、顺序、分数及可信度、经济、成长、风险。弃牌及其他多目标选择自回归，逐步掩码和 STOP。保存候选、掩码、子动作、含 STOP 的联合 log probability、执行结果和策略版本。外部改写动作不可冒充原策略样本。

原生 PyTorch、CleanRL 风格单一训练入口。双缓冲、按批冻结采样版本，2:1 战术与战略更新作初始对照。价值头使用 51 桶 two-hot symlog 回归，明确桶边界、逆变换和饱和率，两网均还原到相同回报单位。胜率头用真实终局 0/1 做 BCE，另预测最终实过数。截断不伪造输局标签。胜率按冻结策略评测 Brier 分数与校准曲线，未校准前不作玩家胜率承诺。

### 4.1　统一 GAE

M3b/M4 每个策略原子步 γ=1。先在完整轨迹上计算 δ_t = r_t + d_t stop_grad(V_next) − V_current，A_t = δ_t + d_t λ A_next，G_t = A_t + V_current。λ 取 0.95–0.97，价值来自对应阶段的冻结采样网络。跨阶段继续递推，算完再拆分到战术和战略缓冲，禁止重复回填。真实终局 d=0，时间截断使用末观测续值并停止递推，不跨 reset。A1 消融只在完成或跳过盲注时折扣 0.975 一次，阶段内为 1。

### 4.2　奖励

赢 +1，输 0。连续未购买刷新从第 4 次起每次 −0.002。单商店最多 30 次策略决策，预留离店动作，异常截断单列。胜率头只取真实胜负，不含微罚。M3a 冷启动进度权重 0.25，盲注内对数分差引导每盲最多 0.02。滚动胜率 10% 到 30% 线性退火至零，M3b/M4 无临时塑形。

按待选槽 small=0、big=1、boss=2，完成或跳过按该槽末端加一，通关为 24。k = clip(3(ante−1)+blind_idx,0,24)，每局维护历史最高值 h。只在 h 上升时给 w[(h_new/24)^1.5−(h_old/24)^1.5]。Hieroglyph 和 Petroglyph 回退 Ante 时不扣分也不重复发奖（crates/jackdaw-core/src/vouchers.rs:98）。实过数不裁为 24。

## 5　验收

1. M1 固定红牌白注全解锁，跑 1000 局规则基线。验证所有阶段、相邻换位、强制牌、默认目标、动作表外执行与退 Ante。记录版本、机器、种子划分、每局决策数与异常。
2. M2 做 200 局结算核对及定向反例。确定局面验证相等，认证界验证不等式，统计预测验证校准。改变真实隐藏牌和 RNG 但固定公开历史与规划样本，观测、候选、排序、策略分布必须不变。覆盖全六骰子、盖牌、销毁、复制、生成牌、经济、控分、预算耗尽。
3. M2 做 10 分钟端到端压测，分别报原子步、策略决策、战术决策、整局每秒、延时分位数及结算次数。3000/1000 原子步每秒为待测目标和优化警戒线。低于 1000 先定位瓶颈再决定批量 Rust、减少预算或调整并行。不得由环境吞吐推算实际训练局数。
4. M3A 规则商店配 Small 战术。M3B 联合训练前验算统一 GAE 切分前后索引一致、跨界续值、终局和截断。M3C 同种子对照候选覆盖、模型规模、折扣和奖励，白注 60% 为研究目标。
5. M4 混合升注，M5 封存 500 个金注未见种子独立评测，再实机锁步。训练、验证、最终测试分离。当前本地 docs/arena.md 记录的 red-1 为红牌白注，不能替代金注验收。
