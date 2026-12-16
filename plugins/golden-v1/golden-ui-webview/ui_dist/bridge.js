/* Tobi UI Bridge v1 client for Golden WebView UI (zero build step). */
(function () {
  var nextRpcId = 1;
  var pending = {};
  var currentContext = null;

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
    var badge = document.getElementById("theme-badge");
    if (badge && msg && msg.theme) {
      badge.textContent = "theme: " + String(msg.theme);
    }
  }

  function applyContext(msg) {
    var ctx = (msg && msg.context) || msg || {};
    currentContext = ctx;
    var el = document.getElementById("context-line");
    if (el) {
      el.textContent =
        "plugin=" +
        String(ctx.plugin_id || "tobi-golden/golden-ui-webview") +
        " view=" +
        String(ctx.view_id || "topology-canvas") +
        " thread=" +
        String(ctx.thread_id || "none");
    }
  }

  function callRpc(method, params) {
    return new Promise(function (resolve, reject) {
      var id = "wv_" + String(nextRpcId++);
      pending[id] = { resolve: resolve, reject: reject };
      postToHost({
        type: "tobi:rpc",
        id: id,
        method: method,
        params: params || {},
      });
    });
  }

  window.addEventListener("message", function (event) {
    var data = event.data;
    if (!data || typeof data !== "object") return;
    if (data.type === "tobi:theme") {
      applyTheme(data);
    } else if (data.type === "tobi:context") {
      applyContext(data);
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
    var btnGraph = document.getElementById("btn-load-graph");
    var btnNotify = document.getElementById("btn-notify");
    var btnExternal = document.getElementById("btn-external");
    var outEl = document.getElementById("graph-output");

    if (btnGraph) {
      btnGraph.addEventListener("click", function () {
        var tid = currentContext && currentContext.thread_id;
        callRpc("ext.tobi-golden.golden-ui-webview.graph", {
          thread_id: tid || undefined,
        })
          .then(function (res) {
            if (outEl) outEl.textContent = JSON.stringify(res, null, 2);
          })
          .catch(function (err) {
            if (outEl) outEl.textContent = "Error: " + String(err.message || err);
          });
      });
    }

    if (btnNotify) {
      btnNotify.addEventListener("click", function () {
        postToHost({
          type: "tobi:notify",
          level: "info",
          message: "Hello from Golden WebView v1!",
        });
      });
    }

    if (btnExternal) {
      btnExternal.addEventListener("click", function () {
        postToHost({
          type: "tobi:open_external",
          url: "https://github.com/tobi-hq/tobi",
        });
      });
    }

    postToHost({ type: "tobi:ready" });
  });
})();
