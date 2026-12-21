-- =====================================================================
-- Roblox Autonomous Bot — Script Enxuto do NPC (ServerScriptService)
-- =====================================================================
-- Escopo intencional (v0.6.0-roblox):
--   1. Recebe falas via HttpService (127.0.0.1:8787) e exibe balão acima do NPC.
--   2. No máximo ANDA simples (Humanoid:MoveTo). Zero gestos/expressões complexas.
--
-- Como configurar no Roblox Studio:
--   1. Game Settings -> Security -> Allow HTTP Requests = ON
--   2. Insira um Rig R15 no Workspace e renomeie para "BotNPC"
--   3. Cole este script em ServerScriptService -> NpcBridge (Script)
--   4. Inicie a ponte no abrir_testador.bat (aba Roblox Studio) e aperte Play!
-- =====================================================================

local HttpService = game:GetService("HttpService")

local BRIDGE_URL = "http://127.0.0.1:8787"
local NPC_NAME = "BotNPC"
local POLL_INTERVAL = 0.3
local ERROR_BACKOFF = 2.0
local MOVE_STEP_STUDS = 8
local WANDER_RADIUS = 10

local lastSeq = 0
local wanderEnabled = false
local spawnPos: Vector3? = nil
local hideToken = 0

local function getNpcParts()
	local npc = workspace:FindFirstChild(NPC_NAME)
	if not npc then
		return nil, nil, nil
	end
	local head = npc:FindFirstChild("Head")
	local hrp = npc:FindFirstChild("HumanoidRootPart")
	local hum = npc:FindFirstChildOfClass("Humanoid")
	return head, hrp, hum
end

local function ensureBubble(head: BasePart)
	local gui = head:FindFirstChild("BotSpeechBubble")
	if gui then
		local lbl = gui:FindFirstChild("SpeechText", true)
		return gui, lbl
	end

	gui = Instance.new("BillboardGui")
	gui.Name = "BotSpeechBubble"
	gui.Adornee = head
	gui.Size = UDim2.fromOffset(260, 88)
	gui.StudsOffset = Vector3.new(0, 2.8, 0)
	gui.AlwaysOnTop = true
	gui.Enabled = false
	gui.Parent = head

	local bg = Instance.new("Frame")
	bg.Size = UDim2.fromScale(1, 1)
	bg.BackgroundColor3 = Color3.fromRGB(251, 247, 241) -- Freijó claro
	bg.BorderSizePixel = 0
	bg.Parent = gui

	local corner = Instance.new("UICorner")
	corner.CornerRadius = UDim.new(0, 12)
	corner.Parent = bg

	local stroke = Instance.new("UIStroke")
	stroke.Color = Color3.fromRGB(138, 83, 42)
	stroke.Thickness = 2
	stroke.Parent = bg

	local lbl = Instance.new("TextLabel")
	lbl.Name = "SpeechText"
	lbl.Size = UDim2.new(1, -18, 1, -14)
	lbl.Position = UDim2.fromOffset(9, 7)
	lbl.BackgroundTransparency = 1
	lbl.TextColor3 = Color3.fromRGB(43, 30, 20)
	lbl.Font = Enum.Font.GothamMedium
	lbl.TextSize = 15
	lbl.TextWrapped = true
	lbl.Text = ""
	lbl.Parent = bg

	return gui, lbl
end

local function showSpeech(text: string, durationSec: number)
	local head = select(1, getNpcParts())
	if not head then
		warn("[NpcBridge] NPC '" .. NPC_NAME .. "' com Head não encontrado no Workspace.")
		return
	end
	local gui, lbl = ensureBubble(head)
	if not lbl then
		return
	end
	lbl.Text = text
	gui.Enabled = true

	hideToken += 1
	local myToken = hideToken
	local dur = math.max(2.0, math.min(15.0, durationSec > 0 and durationSec or 4.0))
	task.delay(dur, function()
		if myToken == hideToken and gui.Parent then
			gui.Enabled = false
		end
	end)
end

local function handleMove(action: string)
	local _, hrp, hum = getNpcParts()
	if not hrp or not hum then
		return
	end
	if not spawnPos then
		spawnPos = hrp.Position
	end

	if action == "stop" then
		wanderEnabled = false
		hum:MoveTo(hrp.Position)
	elseif action == "wander_on" then
		wanderEnabled = true
	elseif action == "wander_off" then
		wanderEnabled = false
	elseif action == "walk_front" then
		hum:MoveTo(hrp.Position + hrp.CFrame.LookVector * MOVE_STEP_STUDS)
	elseif action == "walk_back" then
		hum:MoveTo(hrp.Position - hrp.CFrame.LookVector * MOVE_STEP_STUDS)
	elseif action == "walk_right" then
		hum:MoveTo(hrp.Position + hrp.CFrame.RightVector * MOVE_STEP_STUDS)
	elseif action == "walk_left" then
		hum:MoveTo(hrp.Position - hrp.CFrame.RightVector * MOVE_STEP_STUDS)
	end
end

-- Loop opcional de passeio curto (DESLIGADO por padrão).
task.spawn(function()
	while true do
		task.wait(4.5)
		if wanderEnabled then
			local _, hrp, hum = getNpcParts()
			if hrp and hum then
				if not spawnPos then
					spawnPos = hrp.Position
				end
				local dx = math.random(-WANDER_RADIUS, WANDER_RADIUS)
				local dz = math.random(-WANDER_RADIUS, WANDER_RADIUS)
				hum:MoveTo(spawnPos + Vector3.new(dx, 0, dz))
			end
		end
	end
end)

-- Loop principal de polling HTTP local (127.0.0.1:8787).
print("[NpcBridge] Iniciado. Consultando " .. BRIDGE_URL .. " para '" .. NPC_NAME .. "'.")
while true do
	local ok, raw = pcall(function()
		return HttpService:GetAsync(BRIDGE_URL .. "/npc/next?since=" .. tostring(lastSeq))
	end)

	if not ok then
		task.wait(ERROR_BACKOFF)
	else
		local decodedOk, data = pcall(function()
			return HttpService:JSONDecode(raw)
		end)
		if decodedOk and data and data.ok and type(data.packets) == "table" then
			for _, pkt in ipairs(data.packets) do
				local seq = tonumber(pkt.seq) or 0
				if seq > lastSeq then
					lastSeq = seq
				end
				if pkt.speech_text and pkt.speech_text ~= "" then
					showSpeech(pkt.speech_text, tonumber(pkt.duration_sec) or 4.0)
				end
				if pkt.gesture and pkt.gesture ~= "none" and pkt.gesture ~= "" then
					handleMove(pkt.gesture)
				end
			end
			if tonumber(data.latest_seq) and tonumber(data.latest_seq) > lastSeq then
				lastSeq = tonumber(data.latest_seq)
			end
		end
		task.wait(POLL_INTERVAL)
	end
end
