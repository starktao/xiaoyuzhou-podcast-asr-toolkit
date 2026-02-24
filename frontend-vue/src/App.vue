<script setup>
import { computed, reactive, watch } from "vue";

const form = reactive({
  episodeUrl: "",
  apiKey: "",
});

const state = reactive({
  loading: false,
  apiKeyConfirming: false,
  apiKeyConfirmed: false,
  confirmedRegion: "cn",
  showApiKey: false,
  error: "",
  apiKeyMessage: "",
  copiedMessage: "",
  result: null,
});

const endpoint = "/api/podcast/process";
const validateKeyEndpoint = "/api/auth/validate-key";

const isValidEpisodeUrl = computed(() => {
  const value = form.episodeUrl.trim();
  return /^https?:\/\/(www\.)?xiaoyuzhoufm\.com\/episode\/[a-zA-Z0-9]+/i.test(value);
});

const pendingChecklist = computed(() => {
  const items = [];
  if (!isValidEpisodeUrl.value) {
    items.push("填写有效的小宇宙单集 URL");
  }
  if (!form.apiKey.trim()) {
    items.push("填写 DashScope API 密钥");
  }
  if (form.apiKey.trim() && !state.apiKeyConfirmed) {
    items.push("点击“确认密钥”并校验通过");
  }
  return items;
});

const canSubmit = computed(() => pendingChecklist.value.length === 0);

const asrPillClass = computed(() => {
  if (state.loading) return "is-running";
  if (!state.result) return "is-pending";
  return "is-completed";
});

watch(
  () => form.apiKey,
  () => {
    state.apiKeyConfirmed = false;
    state.confirmedRegion = "cn";
    state.apiKeyMessage = "";
  }
);

function normalizeText(value) {
  if (value == null) return "";
  if (typeof value === "string") return value.trim();
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

function normalizeResult(raw) {
  const payload = raw?.result ?? raw ?? {};
  return {
    episodeId: payload.episode_id || payload.episodeId || payload?.audio_info?.episode_id || "",
    dialogueText: normalizeText(
      payload.dialogue_text || payload.dialogue || payload?.diarization?.dialogue_text
    ),
  };
}

async function handleCopy(text, successMessage) {
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    state.copiedMessage = successMessage;
    window.setTimeout(() => {
      state.copiedMessage = "";
    }, 1600);
  } catch {
    state.error = "复制失败，请检查浏览器剪贴板权限。";
  }
}

async function handleConfirmApiKey() {
  state.error = "";
  state.apiKeyMessage = "";
  state.copiedMessage = "";

  const key = form.apiKey.trim();
  if (!key) {
    state.error = "请先填写 DashScope API 密钥。";
    return;
  }

  state.apiKeyConfirming = true;
  try {
    const response = await fetch(validateKeyEndpoint, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        api_key: key,
        region: "auto",
      }),
    });

    const text = await response.text();
    let data;
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      throw new Error(`后端返回不是合法 JSON：${text.slice(0, 200)}`);
    }

    if (!response.ok) {
      throw new Error(data?.detail || data?.error || data?.message || `请求失败：HTTP ${response.status}`);
    }

    if (!data?.valid) {
      state.apiKeyConfirmed = false;
      state.error = data?.message || "API 密钥错误，请重新填写。";
      return;
    }

    state.apiKeyConfirmed = true;
    state.confirmedRegion = data?.region || "cn";
    state.apiKeyMessage = "API 密钥校验通过。";
  } catch (error) {
    state.apiKeyConfirmed = false;
    state.error = error instanceof Error ? error.message : "API 密钥校验失败。";
  } finally {
    state.apiKeyConfirming = false;
  }
}

async function handleSubmit() {
  state.error = "";
  state.copiedMessage = "";

  if (!canSubmit.value) {
    state.error = `开始处理前请先完成：${pendingChecklist.value.join("；")}。`;
    return;
  }

  state.loading = true;
  try {
    const response = await fetch(endpoint, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        episode_url: form.episodeUrl.trim(),
        api_key: form.apiKey.trim(),
        region: state.confirmedRegion || "cn",
      }),
    });

    const text = await response.text();
    let data;
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      throw new Error(`后端返回不是合法 JSON：${text.slice(0, 200)}`);
    }

    if (!response.ok) {
      throw new Error(data?.detail || data?.error || data?.message || `请求失败：HTTP ${response.status}`);
    }

    state.result = normalizeResult(data);
  } catch (error) {
    state.error = error instanceof Error ? error.message : "未知错误";
  } finally {
    state.loading = false;
  }
}
</script>

<template>
  <main class="page-wrap">
    <section class="qk-card">
      <div class="qk-section-title">
        <h2>小宇宙播客处理工具</h2>
        <span class="qk-status">输入链接并调用后端处理</span>
      </div>

      <label class="qk-label block-gap">
        小宇宙单集链接
        <textarea
          v-model="form.episodeUrl"
          class="qk-textarea"
          placeholder="https://www.xiaoyuzhoufm.com/episode/..."
        />
      </label>

      <label class="qk-label block-gap">
        DashScope API 密钥
        <div class="key-confirm-row">
          <input
            v-model="form.apiKey"
            class="qk-input key-input-grow"
            :type="state.showApiKey ? 'text' : 'password'"
            placeholder="请输入 sk- 开头的密钥"
          />
          <button class="qk-button qk-ghost" type="button" @click="state.showApiKey = !state.showApiKey">
            {{ state.showApiKey ? "隐藏密钥" : "显示明文" }}
          </button>
          <button
            class="qk-button qk-ghost"
            type="button"
            :disabled="state.apiKeyConfirming"
            @click="handleConfirmApiKey"
          >
            {{ state.apiKeyConfirming ? "校验中..." : "确认密钥" }}
          </button>
        </div>
      </label>

      <div class="button-row">
        <button
          class="qk-button"
          :disabled="state.loading || !canSubmit"
          type="button"
          @click="handleSubmit"
        >
          {{ state.loading ? "处理中..." : "开始处理" }}
        </button>
      </div>

      <p v-if="!state.loading && pendingChecklist.length" class="qk-status">
        开始处理前请先完成：{{ pendingChecklist.join("；") }}。
      </p>
      <p v-if="state.error" class="error-text">{{ state.error }}</p>
      <p v-if="state.apiKeyMessage" class="ok-text">{{ state.apiKeyMessage }}</p>
      <p v-if="state.copiedMessage" class="ok-text">{{ state.copiedMessage }}</p>
    </section>

    <section class="qk-card">
      <div class="qk-section-title">
        <h2>流程状态</h2>
      </div>
      <div class="qk-pill-group">
        <div class="qk-pill is-completed">
          <span class="qk-pill-label">输入完成</span>
        </div>
        <div class="qk-pill" :class="asrPillClass">
          <span class="qk-pill-label">语音识别</span>
        </div>
      </div>
    </section>

    <section class="qk-card">
      <div class="qk-section-title">
        <h2>对话文本</h2>
      </div>

      <template v-if="state.result">
        <div class="button-row block-gap">
          <button
            class="qk-button qk-ghost"
            type="button"
            @click="handleCopy(state.result.dialogueText, '已复制对话文本')"
          >
            复制对话
          </button>
        </div>

        <article class="dialogue-fulltext qk-prose">{{ state.result.dialogueText }}</article>
      </template>
      <p v-else class="qk-status">暂无结果，请先提交小宇宙链接。</p>
    </section>
  </main>
</template>
