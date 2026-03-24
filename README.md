# Polymarket Address Trade Monitor Telegram Bot

一个全新的 Python 项目，用于监控 Polymarket 指定地址的最新成交，并按 `chat_id` 隔离推送到 Telegram。

## Features

- 监控多个 Polymarket 钱包地址的最新 `TRADE`
- 通过 Telegram Bot 命令动态维护地址列表
- 每个 `chat_id` 拥有独立地址列表和游标
- 状态持久化到本地 JSON，重启后继续生效
- `/new` 只建立 baseline，不回补旧成交
- 使用 `aiohttp + asyncio`，不依赖 Telegram 第三方 SDK
- 启动后会向状态文件里已存在的各个 `chat_id` 发送一条“Bot 已启动”通知

## Project Structure

- `main.py`：主程序，包含 Telegram 命令处理和轮询调度
- `config.py`：`.env` 加载与配置校验
- `polymarket_client.py`：Polymarket Data API 请求与成交归一化
- `telegram_client.py`：Telegram Bot API `getUpdates` / `sendMessage`
- `state_store.py`：本地 JSON 状态存储
- `requirements.txt`：依赖列表
- `.env.example`：环境变量示例

## Requirements

- Python 3.9+

## Install

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

## .env Example

```dotenv
TELEGRAM_BOT_TOKEN=123456:replace_me
POLYMARKET_POLL_INTERVAL_SECONDS=15
POLYMARKET_ACTIVITY_LIMIT=20
TELEGRAM_POLL_TIMEOUT=30
STATE_FILE=./data/state.json
```

## Run

```bash
python3 main.py
```

## Telegram Commands

- `/start` 或 `/help`
  返回帮助说明
- `/new <0xaddress> [label]`
  新增监控地址。新增时会先拉一次该地址最近成交并写入 baseline，因此不会把旧成交全部推送出来。
- `/list`
  列出当前 `chat_id` 下的所有监控地址
- `/recent <0xaddress|index>`
  查看当前 `chat_id` 下某个监控地址最近 3 笔成交
- `/remove <0xaddress|index>`
  按地址或列表序号删除监控地址

## State File Layout

状态 JSON 至少包含以下字段：

```json
{
  "telegram": {
    "last_update_id": 123
  },
  "chats": {
    "123456789": {
      "addresses": {
        "0xabc...": {
          "label": "whale",
          "last_seen_timestamp": "2026-03-24T10:00:00+00:00",
          "recent_trade_keys": ["trade-key-1", "trade-key-2"]
        }
      }
    }
  }
}
```

## Push Content

新成交消息包含：

- 地址或 label
- `side`
- `outcome`
- `size`
- `price`
- `usdcSize / notional`
- market title
- timestamp
- 对应 `transactionHash` 的 Polygonscan 链接

## Notes

- 只监控 `TRADE`，默认轮询，不包含任何下单能力
- 如果同一地址被多个 chat 监控，会按各自 chat 的独立游标推送
- 使用 `recent_trade_keys` 避免重复推送同一笔成交
- 如果新增地址时 baseline 请求失败，地址不会被写入，避免误推历史成交
