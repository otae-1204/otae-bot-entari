# 逃离塔科夫弹药查询（plugins/eft_helper，已删除）

这个插件已从仓库删除，代码见删除前的历史。它早已是空包：`__init__.py` 为空，不注册任何命令或监听，弹药数据层与绘图代码没有入口引用。

部署时从 `entari.yml` 删掉 `plugins.eft_helper:` 一段；旧部署的 `configs/eft_helper/config.json` 经 `scripts/convert_config.py` 转换时，其内容会作为注释写到 `entari.yml` 末尾。
