/**
 * 极简 XML 构造器。
 *
 * 调用方只描述节点树，转义、缩进和换行统一交给 serializer，
 * 避免在业务代码里拼接 XML 字符串。
 */

/**
 * @typedef {object} XmlNode
 * @property {string} name
 * @property {Record<string, string|number>} attributes
 * @property {string|number|XmlNode[]} children
 */

/**
 * 构造一个 XML 节点。
 * children 为字符串/数字时作为文本内容，为数组时作为子节点。
 * @param {string} name
 * @param {Record<string, string|number>} [attributes]
 * @param {string|number|XmlNode[]} [children]
 * @returns {XmlNode}
 */
export function element(name, attributes = {}, children = []) {
  return { name, attributes, children };
}

function escapeText(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function escapeAttribute(value) {
  return escapeText(value)
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&apos;")
    .replace(/\t/g, "&#9;")
    .replace(/\n/g, "&#10;")
    .replace(/\r/g, "&#13;");
}

function attributesOf(attributes) {
  return Object.entries(attributes)
    .map(([name, value]) => ` ${name}="${escapeAttribute(value)}"`)
    .join("");
}

function renderNode(node, depth) {
  const indent = "  ".repeat(depth);
  const attributes = attributesOf(node.attributes);
  const children = node.children ?? [];

  if (typeof children === "string" || typeof children === "number") {
    return [
      `${indent}<${node.name}${attributes}>${escapeText(children)}</${node.name}>`,
    ];
  }
  if (children.length === 0) {
    return [`${indent}<${node.name}${attributes}></${node.name}>`];
  }
  return [
    `${indent}<${node.name}${attributes}>`,
    ...children.flatMap((child) => renderNode(child, depth + 1)),
    `${indent}</${node.name}>`,
  ];
}

/**
 * 序列化节点树。declaration 为空时不写 XML 声明。
 * @param {XmlNode} root
 * @param {string} [declaration]
 * @returns {string}
 */
export function serialize(root, declaration = "") {
  const lines = declaration ? [declaration] : [];
  lines.push(...renderNode(root, 0));
  return lines.join("\n") + "\n";
}
