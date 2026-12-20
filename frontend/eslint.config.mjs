import { readFileSync } from 'node:fs';
import js from '@eslint/js';
import { defineConfig } from 'eslint/config';
import tseslint from 'typescript-eslint';
import angular from 'angular-eslint';

const legacy = JSON.parse(readFileSync(new URL('./.eslintrc.json', import.meta.url), 'utf8'));
// Preserve the removed angular-eslint no-host-metadata-property rule (allowStatic).
const noDynamicHost = {
  meta: { type: 'suggestion', schema: [], messages: { dynamic: 'Use @HostBinding or @HostListener for dynamic host metadata.' } },
  create(context) {
    return {
      'Decorator[expression.callee.name=/^(Component|Directive)$/] Property[key.name="host"]'(node) {
        if (node.value.type !== 'ObjectExpression') {
          context.report({ node, messageId: 'dynamic' });
          return;
        }
        for (const property of node.value.properties) {
          if (property.type !== 'Property') continue;
          const key = property.key;
          const isStatic = !property.computed && (key.type === 'Identifier' ||
            (key.type === 'Literal' && typeof key.value === 'string' && /^[a-z]/i.test(key.value)));
          const isEmpty = property.value.type === 'Literal' && property.value.value === '';
          if (!isStatic && !isEmpty) context.report({ node: property, messageId: 'dynamic' });
        }
      }
    };
  }
};
delete legacy.overrides[0].rules['@angular-eslint/no-host-metadata-property'];
export default defineConfig([
  { ignores: legacy.ignorePatterns },
  {
    files: ['**/*.ts'],
    extends: [js.configs.recommended, tseslint.configs.recommended, tseslint.configs.stylistic, angular.configs.tsRecommended],
    languageOptions: { parserOptions: legacy.overrides[0].parserOptions },
    processor: angular.processInlineTemplates,
    plugins: { tweebyte: { rules: { 'no-dynamic-host': noDynamicHost } } },
    rules: { ...legacy.overrides[0].rules, 'tweebyte/no-dynamic-host': 'error' }
  },
  {
    files: ['**/*.html'],
    extends: [angular.configs.templateRecommended, angular.configs.templateAccessibility],
    rules: legacy.overrides[1].rules
  }
]);
