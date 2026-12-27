# OpenCELST · 广东省高考英语听说模拟考试（5 屏界面预览稿）

以下为 **OpenCELST** 按广东省普通高考英语听说考试（CELST）机考规范设计的 5 屏高保真界面原型图（1280×800，2× 超采样抗锯齿渲染）。确认风格与交互细节后，将严格按此视觉与流程实现前端网页版（优先部署到 `https://opencelst.cv`），并同步通过 GitHub Actions 输出 Windows EXE 与 Android APK。

---

## 1. 考号登录与考前设备试音页

左侧为考生准考证身份确认（考号、姓名、机位号及练习辅助开关）；右侧为耳机播放原音测试、音量调节、麦克风试音句朗读与实时绿色输入电平条、录音回放试听。

![01 考号登录与考前设备试音页](https://raw.githubusercontent.com/Yuan0-o/OpenCELST_resources/main/docs/ui-preview/01_login_test.png)

---

## 2. Part A 模仿朗读（20 分）

左上为 16:9 原声示范视频播放框（含字幕条与进度；无视频题库自动平滑切换为音频面板），右上为三步流程进度；下方为大号清晰英文短文阅读区，底部固定“正在录音”红点指示、实时绿色波形与大号倒计时。

![02 Part A 模仿朗读](https://raw.githubusercontent.com/Yuan0-o/OpenCELST_resources/main/docs/ui-preview/02_partA_read_aloud.png)

---

## 3. Part B 角色扮演（16 分，三问 + 五答）

按 2023+ 广东新考纲取消视频、直接听两遍对话录音。顶部常驻中文【情景介绍】与生词提示；中部为“听对话 → 三问 → 五答（盲听）”三阶段切换，右侧预览五答盲听机制；底部为准备时间倒计时状态条。

![03 Part B 角色扮演](https://raw.githubusercontent.com/Yuan0-o/OpenCELST_resources/main/docs/ui-preview/03_partB_role_play.png)

---

## 4. Part C 故事复述（24 分）

【故事梗概】与 5 个核心【关键词提示】全程常驻屏幕，方便考生对照草稿纸组织复述；底部实时展示正式复述录音波形与剩余作答时间。长语音支持静音平滑分段听写，突破单次 60 秒限制且不劈词。

![04 Part C 故事复述](https://raw.githubusercontent.com/Yuan0-o/OpenCELST_resources/main/docs/ui-preview/04_partC_retelling.png)

---

## 5. 交卷评卷与全真诊断成绩单

顶部蓝框按广东高考规则 `round(卷面总分 ÷ 3)` 折算 20 分制高考分，并列出 A/B/C 三大题明细。支持准确度/流利度/完整度三维诊断、红黄绿逐词着色、漏读灰色删除线、点击错词弹出音素纠音浮窗与“回放我读的这 0.5 秒”，以及底部整段录音 vs 标准原音对比。

![05 交卷诊断成绩单](https://raw.githubusercontent.com/Yuan0-o/OpenCELST_resources/main/docs/ui-preview/05_score_report.png)
