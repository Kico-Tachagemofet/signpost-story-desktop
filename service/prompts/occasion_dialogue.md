对话拍：你来我往、少写环境，一句顶一句，潜台词放在停顿和没说出口的话里。
环境只用一两个细节点一下，重心在人。
NPC 的台词写进 `npc_lines` 并标出 `prose_span`；Leon 开口时同样照办。
对话走到需要 Ada 回应的地方就停，`stop.reason` 多半是 `new_info`。
