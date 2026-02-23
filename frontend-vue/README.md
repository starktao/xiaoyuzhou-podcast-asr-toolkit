# Frontend (Vue)

This Vue page provides:

- Input a Xiaoyuzhou episode URL
- Input DashScope API key in page
- Validate API key with a confirm button before processing
- Send request to backend processing API
- Display transcript/dialogue result on page
- Copy dialogue content

## Run

```bash
cd frontend-vue
npm install
npm run dev
```

Backend should run at the same time:

```bash
uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload
```

## API contract

Default endpoint:

- `POST /api/auth/validate-key`
- `POST /api/podcast/process`

Request body:

```json
{
  "episode_url": "https://www.xiaoyuzhoufm.com/episode/...",
  "api_key": "sk-..."
}
```

Accepted response fields (any compatible subset works):

- `episode_id`
- `episode_title`
- `audio_url`
- `task_id`
- `task_status`
- `transcript_text`
- `dialogue_text`
- `role_guess`
