import React, { useMemo, useState } from "react";
import { Check, Copy } from "lucide-react";
import { marked, type Token, type Tokens } from "marked";
import hljs from "highlight.js/lib/core";
import bash from "highlight.js/lib/languages/bash";
import css from "highlight.js/lib/languages/css";
import diff from "highlight.js/lib/languages/diff";
import javascript from "highlight.js/lib/languages/javascript";
import json from "highlight.js/lib/languages/json";
import markdown from "highlight.js/lib/languages/markdown";
import python from "highlight.js/lib/languages/python";
import rust from "highlight.js/lib/languages/rust";
import sql from "highlight.js/lib/languages/sql";
import typescript from "highlight.js/lib/languages/typescript";
import xml from "highlight.js/lib/languages/xml";
import yaml from "highlight.js/lib/languages/yaml";

hljs.registerLanguage("bash", bash);
hljs.registerLanguage("sh", bash);
hljs.registerLanguage("css", css);
hljs.registerLanguage("diff", diff);
hljs.registerLanguage("javascript", javascript);
hljs.registerLanguage("js", javascript);
hljs.registerLanguage("json", json);
hljs.registerLanguage("markdown", markdown);
hljs.registerLanguage("md", markdown);
hljs.registerLanguage("python", python);
hljs.registerLanguage("py", python);
hljs.registerLanguage("rust", rust);
hljs.registerLanguage("rs", rust);
hljs.registerLanguage("sql", sql);
hljs.registerLanguage("typescript", typescript);
hljs.registerLanguage("ts", typescript);
hljs.registerLanguage("xml", xml);
hljs.registerLanguage("html", xml);
hljs.registerLanguage("yaml", yaml);
hljs.registerLanguage("yml", yaml);

function decodeEntities(text: string): string {
  return text
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#x27;|&#39;/g, "'")
    .replace(/&amp;/g, "&");
}

/**
 * Converts highlight.js span HTML strictly into React JSX nodes without
 * dangerouslySetInnerHTML or inline style injection.
 */
function renderHljsHtmlToNodes(html: string): React.ReactNode[] {
  const stack: Array<{ cls: string; children: React.ReactNode[] }> = [
    { cls: "", children: [] }
  ];
  const tagRe = /(<span class="([^"]+)">|<\/span>)/g;
  let lastIdx = 0;
  let keyCounter = 0;
  let match: RegExpExecArray | null;

  while ((match = tagRe.exec(html)) !== null) {
    if (match.index > lastIdx) {
      const chunk = decodeEntities(html.slice(lastIdx, match.index));
      if (chunk) {
        stack[stack.length - 1].children.push(chunk);
      }
    }
    if (match[1] === "</span>") {
      if (stack.length > 1) {
        const closed = stack.pop()!;
        keyCounter += 1;
        stack[stack.length - 1].children.push(
          <span key={`tok-${keyCounter}`} className={closed.cls}>
            {closed.children}
          </span>
        );
      }
    } else {
      const safeClass = match[2]
        .split(/\s+/)
        .filter((c) => /^hljs-[a-z0-9_-]+$/i.test(c))
        .join(" ");
      stack.push({ cls: safeClass, children: [] });
    }
    lastIdx = tagRe.lastIndex;
  }

  if (lastIdx < html.length) {
    const tail = decodeEntities(html.slice(lastIdx));
    if (tail) {
      stack[stack.length - 1].children.push(tail);
    }
  }

  while (stack.length > 1) {
    const dangling = stack.pop()!;
    keyCounter += 1;
    stack[stack.length - 1].children.push(
      <span key={`tok-${keyCounter}`} className={dangling.cls}>
        {dangling.children}
      </span>
    );
  }

  return stack[0].children;
}

const CodeBlock: React.FC<{ code: string; lang?: string }> = React.memo(({ code, lang }) => {
  const [copied, setCopied] = useState(false);

  const highlightedNodes = useMemo(() => {
    const cleanLang = (lang || "").trim().toLowerCase();
    try {
      const res =
        cleanLang && hljs.getLanguage(cleanLang)
          ? hljs.highlight(code, { language: cleanLang, ignoreIllegals: true })
          : hljs.highlightAuto(code);
      return renderHljsHtmlToNodes(res.value);
    } catch {
      return [code];
    }
  }, [code, lang]);

  const handleCopy = () => {
    void navigator.clipboard?.writeText?.(code);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  };

  return (
    <div className="code-block-wrap">
      <div className="code-block-header">
        <span>{lang?.trim() || "text"}</span>
        <button
          type="button"
          className="btn btn-sm"
          onClick={handleCopy}
          aria-label="Copy code block"
        >
          {copied ? <Check size={12} aria-hidden="true" /> : <Copy size={12} aria-hidden="true" />}
          <span>{copied ? "Copied" : "Copy"}</span>
        </button>
      </div>
      <pre className="code-block">
        <code className="hljs">{highlightedNodes}</code>
      </pre>
    </div>
  );
});

CodeBlock.displayName = "CodeBlock";

function isSafeHref(href: string): boolean {
  try {
    const url = new URL(href, "http://localhost");
    return url.protocol === "http:" || url.protocol === "https:";
  } catch {
    return false;
  }
}

function renderInlineTokens(tokens: Token[] | undefined, keyPrefix: string): React.ReactNode[] {
  if (!tokens) return [];
  return tokens.map((tok, idx) => {
    const k = `${keyPrefix}-${idx}`;
    switch (tok.type) {
      case "text": {
        const nested = (tok as Tokens.Text).tokens;
        return nested ? (
          <React.Fragment key={k}>{renderInlineTokens(nested, k)}</React.Fragment>
        ) : (
          tok.raw
        );
      }
      case "strong":
        return <strong key={k}>{renderInlineTokens((tok as Tokens.Strong).tokens, k)}</strong>;
      case "em":
        return <em key={k}>{renderInlineTokens((tok as Tokens.Em).tokens, k)}</em>;
      case "del":
        return <del key={k}>{renderInlineTokens((tok as Tokens.Del).tokens, k)}</del>;
      case "codespan":
        return (
          <code key={k} className="markdown-inline-code">
            {(tok as Tokens.Codespan).text}
          </code>
        );
      case "br":
        return <br key={k} />;
      case "escape":
        return (tok as Tokens.Escape).text;
      case "link": {
        const link = tok as Tokens.Link;
        if (!isSafeHref(link.href)) {
          return link.text;
        }
        return (
          <a key={k} href={link.href} target="_blank" rel="noreferrer noopener">
            {renderInlineTokens(link.tokens, k)}
          </a>
        );
      }
      default:
        return tok.raw;
    }
  });
}

function renderBlockTokens(tokens: Token[], keyPrefix: string): React.ReactNode[] {
  return tokens.map((tok, idx) => {
    const k = `${keyPrefix}-${idx}`;
    switch (tok.type) {
      case "space":
        return null;
      case "heading": {
        const h = tok as Tokens.Heading;
        const inner = renderInlineTokens(h.tokens, k);
        if (h.depth === 1) return <h1 key={k}>{inner}</h1>;
        if (h.depth === 2) return <h2 key={k}>{inner}</h2>;
        if (h.depth === 3) return <h3 key={k}>{inner}</h3>;
        return <h4 key={k}>{inner}</h4>;
      }
      case "paragraph":
        return <p key={k}>{renderInlineTokens((tok as Tokens.Paragraph).tokens, k)}</p>;
      case "code": {
        const c = tok as Tokens.Code;
        return <CodeBlock key={k} code={c.text} lang={c.lang} />;
      }
      case "blockquote":
        return (
          <blockquote key={k}>
            {renderBlockTokens((tok as Tokens.Blockquote).tokens, k)}
          </blockquote>
        );
      case "list": {
        const list = tok as Tokens.List;
        const items = list.items.map((item, itemIdx) => (
          <li key={`${k}-li-${itemIdx}`}>
            {item.tokens ? renderBlockTokens(item.tokens, `${k}-li-${itemIdx}`) : item.text}
          </li>
        ));
        return list.ordered ? <ol key={k}>{items}</ol> : <ul key={k}>{items}</ul>;
      }
      case "hr":
        return <hr key={k} className="settings-divider" />;
      case "table": {
        const tbl = tok as Tokens.Table;
        return (
          <table key={k} className="data-table">
            <thead>
              <tr>
                {tbl.header.map((cell, cIdx) => (
                  <th key={`${k}-h-${cIdx}`}>{renderInlineTokens(cell.tokens, `${k}-h-${cIdx}`)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {tbl.rows.map((row, rIdx) => (
                <tr key={`${k}-r-${rIdx}`}>
                  {row.map((cell, cIdx) => (
                    <td key={`${k}-c-${rIdx}-${cIdx}`}>
                      {renderInlineTokens(cell.tokens, `${k}-c-${rIdx}-${cIdx}`)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        );
      }
      case "text": {
        const t = tok as Tokens.Text;
        return t.tokens ? (
          <p key={k}>{renderInlineTokens(t.tokens, k)}</p>
        ) : (
          <p key={k}>{t.raw}</p>
        );
      }
      default:
        return <p key={k}>{tok.raw}</p>;
    }
  });
}

export const MarkdownContent: React.FC<{ content: string }> = React.memo(({ content }) => {
  const rendered = useMemo(() => {
    if (!content) return null;
    const tokens = marked.lexer(content);
    return renderBlockTokens(tokens, "md");
  }, [content]);

  return <div className="markdown-body">{rendered}</div>;
});

MarkdownContent.displayName = "MarkdownContent";
