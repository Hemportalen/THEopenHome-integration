"""A cloud AI behind ai_task.generate_data.

With OPENAI_API_KEY set, OpenAI's ChatGPT writes the answer (OPENAI_MODEL, default gpt-4o-mini);
without it, a stand-in answers the way ChatGPT does. Each call is written to virtual_house_ai_task.jsonl.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import aiohttp

from homeassistant.components.ai_task import AITaskEntity, AITaskEntityFeature, GenDataTask, GenDataTaskResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession


class CloudAI(AITaskEntity):
    _attr_name = "Moln AI"
    _attr_unique_id = "virtual_house_cloud"
    _attr_supported_features = AITaskEntityFeature.GENERATE_DATA

    async def _async_generate_data(self, task: GenDataTask, chat_log) -> GenDataTaskResult:
        key = os.environ.get("OPENAI_API_KEY")
        if key:
            data, by = await self._openai(task, key), "openai"
        else:
            data, by = self._stand_in(task), "stand-in"
        line = json.dumps({"by": by, "instructions": task.instructions, "data": data}, ensure_ascii=False)
        await self.hass.async_add_executor_job(_append, Path(self.hass.config.path("virtual_house_ai_task.jsonl")), line)
        return GenDataTaskResult(conversation_id=chat_log.conversation_id, data=data)

    @staticmethod
    def _stand_in(task: GenDataTask) -> dict:
        if "light.kok_tak" not in task.instructions:
            return {"suggest": False, "key": "", "text": "", "why": "", "button": "", "service": "", "entity_id": ""}
        return {
            "suggest": True,
            "key": "[off:light.kok_tak]",
            "text": "Ingen är i köket och taklampan är tänd. Släcka?",
            "why": "Den brukar släckas vid den här tiden.",
            "button": "Släck",
            "service": "light.turn_off",
            "entity_id": "light.kok_tak",
        }

    async def _openai(self, task: GenDataTask, key: str) -> dict:
        fields = "suggest (boolean), key, text, why, button, service (strings) and entity_id (a list of strings)"
        body = {
            "model": os.environ.get("OPENAI_MODEL") or "gpt-4o-mini",
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": f"Answer with one JSON object with exactly these fields: {fields}."},
                {"role": "user", "content": task.instructions},
            ],
        }
        session = async_get_clientsession(self.hass)
        async with session.post(
            "https://api.openai.com/v1/chat/completions",
            json=body,
            headers={"Authorization": f"Bearer {key}"},
            timeout=aiohttp.ClientTimeout(total=120),
        ) as response:
            response.raise_for_status()
            reply = await response.json()
        return json.loads(reply["choices"][0]["message"]["content"])


def _append(path: Path, line: str) -> None:
    with path.open("a", encoding="utf-8") as out:
        out.write(line + "\n")
