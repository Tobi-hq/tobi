/**
 * BrandLogoIcon & ModelBrandIcon — monochrome official AI vendor and model
 * brand SVG logos sourced from `@lobehub/icons-static-svg` (MIT).
 *
 * Rendered via CSS `mask-image` + `backgroundColor: currentColor` so logos stay
 * crisp at any DPI and automatically adapt to light/dark theme tokens.
 */
import anthropicSvg from '@lobehub/icons-static-svg/icons/anthropic.svg';
import azureSvg from '@lobehub/icons-static-svg/icons/azure.svg';
import baichuanSvg from '@lobehub/icons-static-svg/icons/baichuan.svg';
import bedrockSvg from '@lobehub/icons-static-svg/icons/bedrock.svg';
import claudeSvg from '@lobehub/icons-static-svg/icons/claude.svg';
import cohereSvg from '@lobehub/icons-static-svg/icons/cohere.svg';
import deepseekSvg from '@lobehub/icons-static-svg/icons/deepseek.svg';
import doubaoSvg from '@lobehub/icons-static-svg/icons/doubao.svg';
import geminiSvg from '@lobehub/icons-static-svg/icons/gemini.svg';
import gemmaSvg from '@lobehub/icons-static-svg/icons/gemma.svg';
import googleSvg from '@lobehub/icons-static-svg/icons/google.svg';
import grokSvg from '@lobehub/icons-static-svg/icons/grok.svg';
import groqSvg from '@lobehub/icons-static-svg/icons/groq.svg';
import huggingfaceSvg from '@lobehub/icons-static-svg/icons/huggingface.svg';
import hunyuanSvg from '@lobehub/icons-static-svg/icons/hunyuan.svg';
import internlmSvg from '@lobehub/icons-static-svg/icons/internlm.svg';
import kimiSvg from '@lobehub/icons-static-svg/icons/kimi.svg';
import lmstudioSvg from '@lobehub/icons-static-svg/icons/lmstudio.svg';
import metaSvg from '@lobehub/icons-static-svg/icons/meta.svg';
import minimaxSvg from '@lobehub/icons-static-svg/icons/minimax.svg';
import mistralSvg from '@lobehub/icons-static-svg/icons/mistral.svg';
import moonshotSvg from '@lobehub/icons-static-svg/icons/moonshot.svg';
import nvidiaSvg from '@lobehub/icons-static-svg/icons/nvidia.svg';
import ollamaSvg from '@lobehub/icons-static-svg/icons/ollama.svg';
import openaiSvg from '@lobehub/icons-static-svg/icons/openai.svg';
import openrouterSvg from '@lobehub/icons-static-svg/icons/openrouter.svg';
import perplexitySvg from '@lobehub/icons-static-svg/icons/perplexity.svg';
import qwenSvg from '@lobehub/icons-static-svg/icons/qwen.svg';
import siliconcloudSvg from '@lobehub/icons-static-svg/icons/siliconcloud.svg';
import sparkSvg from '@lobehub/icons-static-svg/icons/spark.svg';
import stepfunSvg from '@lobehub/icons-static-svg/icons/stepfun.svg';
import togetherSvg from '@lobehub/icons-static-svg/icons/together.svg';
import vertexaiSvg from '@lobehub/icons-static-svg/icons/vertexai.svg';
import vllmSvg from '@lobehub/icons-static-svg/icons/vllm.svg';
import wenxinSvg from '@lobehub/icons-static-svg/icons/wenxin.svg';
import xiaomimimoSvg from '@lobehub/icons-static-svg/icons/xiaomimimo.svg';
import yiSvg from '@lobehub/icons-static-svg/icons/yi.svg';
import zaiSvg from '@lobehub/icons-static-svg/icons/zai.svg';

import { Icon, cx } from './primitives';

const PROVIDER_BRAND_SVGS: Record<string, string> = {
  anthropic: anthropicSvg,
  claude: claudeSvg,
  openai: openaiSvg,
  deepseek: deepseekSvg,
  gemini: geminiSvg,
  google: googleSvg,
  'google-gemini': geminiSvg,
  openrouter: openrouterSvg,
  'local-vllm': vllmSvg,
  vllm: vllmSvg,
  ollama: ollamaSvg,
  lmstudio: lmstudioSvg,
  'lm-studio': lmstudioSvg,
  zai: zaiSvg,
  'z.ai': zaiSvg,
  zhipu: zaiSvg,
  glm: zaiSvg,
  chatglm: zaiSvg,
  bigmodel: zaiSvg,
  moonshot: moonshotSvg,
  kimi: kimiSvg,
  minimax: minimaxSvg,
  qwen: qwenSvg,
  dashscope: qwenSvg,
  alibaba: qwenSvg,
  mistral: mistralSvg,
  xai: grokSvg,
  grok: grokSvg,
  groq: groqSvg,
  together: togetherSvg,
  perplexity: perplexitySvg,
  siliconflow: siliconcloudSvg,
  siliconcloud: siliconcloudSvg,
  cohere: cohereSvg,
  azure: azureSvg,
  'azure-openai': azureSvg,
  bedrock: bedrockSvg,
  'aws-bedrock': bedrockSvg,
  vertex: vertexaiSvg,
  vertexai: vertexaiSvg,
  huggingface: huggingfaceSvg,
  hf: huggingfaceSvg,
  nvidia: nvidiaSvg,
  doubao: doubaoSvg,
  volcengine: doubaoSvg,
  ark: doubaoSvg,
  hunyuan: hunyuanSvg,
  stepfun: stepfunSvg,
  yi: yiSvg,
  '01ai': yiSvg,
  baichuan: baichuanSvg,
  spark: sparkSvg,
  xfyun: sparkSvg,
  wenxin: wenxinSvg,
  qianfan: wenxinSvg,
  baidu: wenxinSvg,
  internlm: internlmSvg,
  xiaomi: xiaomimimoSvg,
  mimo: xiaomimimoSvg,
};

const MODEL_BRAND_RULES: readonly { pattern: RegExp; svg: string }[] = [
  { pattern: /claude/, svg: claudeSvg },
  { pattern: /anthropic/, svg: anthropicSvg },
  {
    pattern: /(^|[/_\-.])(gpt|chatgpt|o1|o3|o4|codex|dall-e|whisper|text-embedding)($|[/_\-.0-9])|openai/,
    svg: openaiSvg,
  },
  { pattern: /deepseek/, svg: deepseekSvg },
  { pattern: /(^|[/_\-.])gemma/, svg: gemmaSvg },
  { pattern: /gemini|imagen|veo|palm/, svg: geminiSvg },
  { pattern: /(^|[/_\-.])(glm|chatglm|codegeex|zai)|zhipu/, svg: zaiSvg },
  { pattern: /kimi/, svg: kimiSvg },
  { pattern: /moonshot/, svg: moonshotSvg },
  { pattern: /minimax|abab/, svg: minimaxSvg },
  { pattern: /qwen|qwq|qvq/, svg: qwenSvg },
  { pattern: /llama|meta-llama/, svg: metaSvg },
  { pattern: /mistral|mixtral|codestral|pixtral|ministral|devstral/, svg: mistralSvg },
  { pattern: /grok/, svg: grokSvg },
  { pattern: /doubao/, svg: doubaoSvg },
  { pattern: /(^|[/_\-.])hy\d|hunyuan/, svg: hunyuanSvg },
  { pattern: /mimo|xiaomi/, svg: xiaomimimoSvg },
  { pattern: /(^|[/_\-.])step[-_\d]|stepfun/, svg: stepfunSvg },
  { pattern: /(^|[/_\-.])yi[-_\d]/, svg: yiSvg },
  { pattern: /baichuan/, svg: baichuanSvg },
  { pattern: /command-|cohere/, svg: cohereSvg },
  { pattern: /sonar|perplexity/, svg: perplexitySvg },
  { pattern: /nemotron|nvidia/, svg: nvidiaSvg },
  { pattern: /ernie|wenxin/, svg: wenxinSvg },
  { pattern: /internlm/, svg: internlmSvg },
  { pattern: /spark/, svg: sparkSvg },
];

/** Resolve an official monochrome brand SVG data URL for a provider ID, if available. */
export function resolveProviderBrandLogo(providerName?: string | null): string | null {
  const key = String(providerName ?? '').trim().toLowerCase();
  if (!key) return null;
  if (PROVIDER_BRAND_SVGS[key]) return PROVIDER_BRAND_SVGS[key];
  const compactKey = key.replace(/[\s_]+/g, '-');
  if (PROVIDER_BRAND_SVGS[compactKey]) return PROVIDER_BRAND_SVGS[compactKey];
  return null;
}

/** Resolve an official monochrome brand SVG data URL for a model ID or fallback provider. */
export function resolveModelBrandLogo(
  modelId?: string | null,
  providerName?: string | null,
): string | null {
  const raw = String(modelId ?? '').trim().toLowerCase();
  if (raw) {
    const tail = raw.includes('/') ? raw.slice(raw.lastIndexOf('/') + 1) : raw;
    for (const { pattern, svg } of MODEL_BRAND_RULES) {
      if (pattern.test(tail) || pattern.test(raw)) {
        return svg;
      }
    }
  }
  return resolveProviderBrandLogo(providerName);
}

/** Render a theme-aware monochrome SVG brand logo via CSS `mask-image`. */
export function BrandLogoIcon({
  src,
  size = 16,
  className,
  label,
}: {
  src: string;
  size?: number;
  className?: string;
  label?: string;
}) {
  return (
    <span
      role={label ? 'img' : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      style={{
        width: size,
        height: size,
        WebkitMaskImage: `url("${src}")`,
        maskImage: `url("${src}")`,
        WebkitMaskRepeat: 'no-repeat',
        maskRepeat: 'no-repeat',
        WebkitMaskPosition: 'center',
        maskPosition: 'center',
        WebkitMaskSize: 'contain',
        maskSize: 'contain',
        backgroundColor: 'currentColor',
      }}
      className={cx('inline-block shrink-0 align-middle', className)}
    />
  );
}

/** Render a model/provider brand logo when known, or fall back to a Kubai icon. */
export function ModelBrandIcon({
  modelId,
  providerName,
  fallbackIcon = 'deployed_code',
  size = 16,
  className,
}: {
  modelId?: string | null;
  providerName?: string | null;
  fallbackIcon?: string;
  size?: number;
  className?: string;
}) {
  const logo = resolveModelBrandLogo(modelId, providerName);
  if (logo) {
    return <BrandLogoIcon src={logo} size={size} className={className} />;
  }
  return <Icon name={fallbackIcon} size={size} className={className} />;
}

/** Official Tobi black-eared kite brand mark SVG (`assets/brand/tobi-mark.svg`). */
export function TobiLogoMark({
  size = 20,
  className,
  label,
}: {
  size?: number;
  className?: string;
  label?: string;
}) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 512 512"
      width={size}
      height={size}
      role={label ? 'img' : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      className={cx('inline-block shrink-0 align-middle', className)}
    >
      <path
        fill="currentColor"
        fillRule="evenodd"
        d="M 224 116 C 292 116, 336 128, 376 150 C 418 158, 456 176, 462 208 C 465 224, 460 238, 452 248 C 450 251, 446 250, 444 246 C 434 226, 414 218, 392 220 C 358 223, 335 242, 330 272 C 326 298, 335 326, 344 362 C 347 376, 343 388, 332 394 C 318 402, 292 406, 260 406 C 192 406, 128 392, 70 370 C 54 364, 46 350, 50 334 C 56 310, 66 274, 80 234 C 104 166, 152 116, 224 116 Z M 328 155 C 272 138, 194 142, 148 178 C 114 205, 114 250, 150 273 C 182 293, 228 291, 268 271 C 275 267, 271 258, 264 260 C 228 271, 188 270, 166 253 C 142 235, 143 207, 169 189 C 208 162, 272 157, 324 168 C 332 170, 335 157, 328 155 Z M 271.5 196 A 20.5 20.5 0 1 0 312.5 196 A 20.5 20.5 0 1 0 271.5 196 Z M 283.5 197 A 10.5 10.5 0 1 0 304.5 197 A 10.5 10.5 0 1 0 283.5 197 Z M 374 167 C 388 171, 398 182, 398 194 C 398 202, 392 206, 382 207 C 358 209, 334 214, 310 222 C 303 224, 300 216, 307 213 C 330 202, 352 197, 366 194 C 372 192, 372 182, 366 174 C 363 169, 368 165, 374 167 Z"
      />
    </svg>
  );
}
