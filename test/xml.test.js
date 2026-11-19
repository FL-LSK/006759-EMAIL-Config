import test from "node:test";
import assert from "node:assert/strict";

import { element as el, serialize } from "../src/xml.js";

test("按层级缩进序列化节点树", () => {
  const doc = el("root", { version: "1" }, [
    el("child", {}, "text"),
    el("nested", {}, [el("value", {}, 42)]),
  ]);
  assert.equal(
    serialize(doc, '<?xml version="1.0"?>'),
    [
      '<?xml version="1.0"?>',
      '<root version="1">',
      "  <child>text</child>",
      "  <nested>",
      "    <value>42</value>",
      "  </nested>",
      "</root>",
      "",
    ].join("\n"),
  );
});

test("文本内容转义 & < >，不转义引号", () => {
  const xml = serialize(el("root", {}, '<a & b> "q"'));
  assert.equal(xml, '<root>&lt;a &amp; b&gt; "q"</root>\n');
});

test("属性转义引号、控制字符和 XML 特殊字符", () => {
  const xml = serialize(el("root", { title: "a\"b'c&<>" + "\t\n\r" }, []));
  assert.equal(
    xml,
    '<root title="a&quot;b&apos;c&amp;&lt;&gt;&#9;&#10;&#13;"></root>\n',
  );
});

test("空元素使用显式闭合标签", () => {
  assert.equal(serialize(el("root", {}, [])), "<root></root>\n");
});

test("属性保持插入顺序，数字自动转字符串", () => {
  const xml = serialize(el("root", { second: 2, first: "1" }, []));
  assert.equal(xml, '<root second="2" first="1"></root>\n');
});

test("不传声明时直接输出根节点", () => {
  assert.ok(serialize(el("root", {}, [])).startsWith("<root"));
});
