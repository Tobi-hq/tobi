/* Tobi UI Bridge v1 client for Black-Eared Kite (黑耳鸢) companion pet. */
(function () {
  var nextRpcId = 1;
  var pending = {};

  function postToHost(payload) {
    if (window.parent && window.parent !== window) {
      window.parent.postMessage(payload, "*");
    }
  }

  function applyTheme(msg) {
    var tokens = msg && msg.tokens;
    if (tokens && typeof tokens === "object") {
      Object.keys(tokens).forEach(function (key) {
        if (key.indexOf("--") === 0) {
          document.documentElement.style.setProperty(key, String(tokens[key]));
        }
      });
    }
  }

  function applyActivity(activity) {
    var ev = (activity && activity.activity) || activity || {};
    var runway = document.getElementById("runway");
    var labelEl = document.getElementById("kite-label");
    var glyphEl = document.getElementById("state-glyph");
    var kvEl = document.getElementById("kv-badge");
    if (!runway || !labelEl || !glyphEl) return;

    var agentState = String(ev.agent_state || "idle");
    var toolKind = ev.tool_kind ? String(ev.tool_kind) : "";
    var ttlExpired = Boolean(ev.ttl_expired);
    var visual = "napping";
    var label = "黑耳鸢 · Perched";
    var glyph = "";

    if (agentState === "awaiting_approval") {
      visual = "alert";
      label = "黑耳鸢 · Awaiting Approval";
      glyph = "!";
    } else if (agentState === "folding") {
      visual = "folding";
      label = "黑耳鸢 · Folding Context";
      glyph = "✈";
    } else if (agentState === "running_tool" || agentState === "thinking") {
      visual = "working";
      label = toolKind
        ? "黑耳鸢 · Soaring (" + toolKind + ")"
        : "黑耳鸢 · Thinking";
      glyph = "~";
    } else if (agentState === "error") {
      visual = "error";
      label = "黑耳鸢 · Ruffled";
      glyph = "×";
    } else if (agentState === "completed") {
      visual = "completed";
      label = "黑耳鸢 · Gliding";
      glyph = "✓";
    } else if (ttlExpired || agentState === "idle") {
      visual = "napping";
      label = ttlExpired ? "黑耳鸢 · Napping (TTL)" : "黑耳鸢 · Napping";
      glyph = "zZ";
    }

    runway.setAttribute("data-kite-state", visual);
    labelEl.textContent = label;
    glyphEl.textContent = glyph;

    if (kvEl) {
      if (typeof ev.kv_hit_rate === "number" && isFinite(ev.kv_hit_rate)) {
        kvEl.hidden = false;
        kvEl.textContent = "KV " + Math.round(ev.kv_hit_rate * 100) + "%";
      } else {
        kvEl.hidden = true;
      }
    }
  }

  function callRpc(method, params) {
    return new Promise(function (resolve, reject) {
      var id = "kite_" + String(nextRpcId++);
      pending[id] = { resolve: resolve, reject: reject };
      postToHost({
        type: "tobi:rpc",
        id: id,
        method: method,
        params: params || {},
      });
    });
  }

  function giveTreat() {
    callRpc("ext.tobi-golden.golden-pet-tobi-kite.feed", {})
      .then(function (res) {
        postToHost({
          type: "tobi:notify",
          level: "success",
          message: (res && res.message) || "Tobi Kite caught a treat!",
        });
      })
      .catch(function (err) {
        postToHost({
          type: "tobi:notify",
          level: "warn",
          message: String((err && err.message) || err),
        });
      });
  }

  window.addEventListener("message", function (event) {
    var data = event.data;
    if (!data || typeof data !== "object") return;
    if (data.type === "tobi:theme") {
      applyTheme(data);
    } else if (data.type === "tobi:activity") {
      applyActivity(data);
    } else if (data.type === "tobi:context") {
      callRpc("ext.tobi-golden.golden-pet-tobi-kite.state", {}).catch(function () {});
    } else if (data.type === "tobi:rpc:response") {
      var req = pending[data.id];
      if (!req) return;
      delete pending[data.id];
      if (data.error) {
        req.reject(new Error(data.error.message || "RPC error"));
      } else {
        req.resolve(data.result);
      }
    }
  });

  document.addEventListener("DOMContentLoaded", function () {
    var avatar = document.getElementById("kite-avatar");
    var feedBtn = document.getElementById("feed-btn");
    if (avatar) avatar.addEventListener("click", giveTreat);
    if (feedBtn) feedBtn.addEventListener("click", giveTreat);
    postToHost({ type: "tobi:ready" });
  });
})();
