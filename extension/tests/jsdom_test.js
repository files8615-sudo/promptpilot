import { JSDOM } from "jsdom";

const manifestCsp = "script-src 'self'; object-src 'none'; connect-src 'self' https://*.supabase.co http://localhost:8000 http://localhost:8001;";

const html = `
<!DOCTYPE html>
<html>
<head>
  <meta http-equiv="Content-Security-Policy" content="${manifestCsp}">
</head>
<body>
  <script>
    window.inlineScriptExecuted = true;
  </script>
</body>
</html>
`;

const dom = new JSDOM(html, { runScripts: "dangerously" });
console.log("inlineScriptExecuted:", dom.window.inlineScriptExecuted);
