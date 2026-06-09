rm -rf ~/.codex && mkdir -p ~/.codex
cat > ~/.codex/config.toml << 'EOF'
model_provider = "aigocode"
model = "gpt-5.4"
model_reasoning_effort = "high"
disable_response_storage = true
preferred_auth_method = "apikey"
[model_providers.aigocode]
name = "aigocode"
base_url = "https://api.aigocode.com"
wire_api = "responses"
requires_openai_auth = true
EOF
cat > ~/.codex/auth.json << 'EOF'
{
  "OPENAI_API_KEY": "sk-f80910d534ef5e2698e9c73d8fb12ecd4ee095c24e94cfcc685e8c3fc430c6e2"
}
EOF