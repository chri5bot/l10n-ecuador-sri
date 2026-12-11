const globals = require("globals");
const jsdoc = require("eslint-plugin-jsdoc");

module.exports = [
  {
    plugins: {jsdoc},
    languageOptions: {
      globals: {
        odoo: "readonly",
        owl: "readonly",
        luxon: "readonly",
        QUnit: "readonly",
        ...globals.browser,
      },
      ecmaVersion: 2024,
      sourceType: "module",
    },
    rules: {
      "no-undef": "error",
      "no-unused-vars": "warn",
      "no-debugger": "error",
      eqeqeq: "warn",
      "no-var": "warn",
      "prefer-const": "warn",
      "jsdoc/check-param-names": "warn",
      "jsdoc/check-tag-names": "warn",
    },
  },
];
