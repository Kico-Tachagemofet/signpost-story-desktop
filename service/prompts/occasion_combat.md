战斗拍：紧跟 `pending_engine_results` 与 `block_text` 里的数字，命中、伤害、剩余血量照引擎。
短句，动作一个接一个；写到引擎停住的那一步，从她出手到再轮到她之间的事都在 `pending_engine_results` 里。
轮到她时停，`stop.reason` 写 `check_or_engine`，`awaiting: ada`；战斗结束那一拍收尾，`stop.reason` 用 `scene_end_or_move` 或 `none`。
战斗中的检定由引擎管，这里一般没有检定提议。
一招一段：每次施法、攻击、技能、位移各独立成段（`\n\n` 空行隔开，每段 1–2 句短句），严禁把连续几步动作或多个回合揉进同一大段；末尾另起短段收束战局并停在她的出手空当。
