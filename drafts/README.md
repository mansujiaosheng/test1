# drafts —— 候选文案

命名规则：`<产品>_<实验编号>_<改动摘要>.txt`，文件名会原样出现在报告里。

```
p01_v0_baseline.txt      对照组，不要删
p01_e01_summary.txt
p01_e02_taskorder.txt
p01_e03_scenario.txt
p01_e04_spec.txt
p01_e05_position.txt
p01_e06_trim.txt
```

规则：

1. 一个文件 = 一个版本，UTF-8 纯文本，正文用空行分段。
2. 一次只改一个主要变量，否则分数变化说不清原因。
3. 提交前先 `python geo_run.py check drafts/ --product P01`，error 的先改再提交。
4. 事实清单之外的东西一概不写；拿不准就写「未列明」。

`p01_v0_baseline.txt` 是练习站 P01 上拿过第 3 名的样例稿（1368 字），可直接当对照组。
