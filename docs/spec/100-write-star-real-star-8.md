# write_star_real_star_8: 双精度列表定向输出宽指数范围验证

## 问题

`write_star_real_star_8.f` 使用列表定向输出（`write(6, *) val`）输出双精度浮点数，
指数范围覆盖 `10^-31` 到 `10^30`，验证双精度 REAL\*8 在 wide exponent range 下的格式化正确性。

## 根因

已有 spec `10-list-directed-real-format.md` 定义了双精度列表定向输出的格式规范。
本案例是该规范在指数范围 `-31 ~ +30` 下的完整验证，无需修改 runtime 或 pipeline。

## 修改

无需修改。

## 影响

- **PASS**: write_star_real_star_8
- 确认双精度 E 格式 ` d.dddddddddddddddE±ddd`（23 字符，右对齐到 26 字符字段宽）在宽指数范围下正确
- 确认 E/F 格式切换阈值（|val| < 0.1 或 |val| >= 10^17 使用 E 格式）工作正确
