<script setup lang="ts">
import { computed, ref } from 'vue'
import { Button } from '@/components/ui/button'
import { FileUp } from 'lucide-vue-next'
import { Textarea } from '@/components/ui/textarea'
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { parseAttachments, submitModelingTask } from '@/apis/submitModelingApi'
import type { AttachmentSummary } from '@/apis/submitModelingApi'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Rocket } from 'lucide-vue-next'
import { useRouter } from 'vue-router'
import { useTaskStore } from '@/stores/task'

const taskStore = useTaskStore()

const currentStep = ref(1)

// 表单数据
const uploadedFiles = ref<File[]>([])
const question = ref('')
const selectedOptions = ref({
  template: '国赛',
  language: '中文',
  format: 'Markdown',
})

const selectConfig = [
  {
    key: '模板',
    label: '选择模板',
    options: ['国赛', '美赛'],
  },
  {
    key: '语言',
    label: '选择语言',
    options: ['中文', '英文'],
  },
  {
    key: '格式',
    label: '选择格式',
    options: ['Markdown', 'LaTeX'],
  },
]

// 添加状态控制
const showUploadSuccess = ref(false)

// 本题没有数据文件时跳过上传
const noDataFile = ref(false)

// 附件解析状态
const attachments = ref<AttachmentSummary[]>([])
const parsing = ref(false)
const parseError = ref('')
const attachmentWarnings = ref<string[]>([])
const visionConfigured = ref(true)
// 图片文字描述：文件名 -> 说明
const imageDescriptions = ref<Record<string, string>>({})

const imageAttachments = computed(() =>
  attachments.value.filter((item) => item.kind === 'image')
)

const kindText = (item: AttachmentSummary) =>
  item.kind === 'text' ? '文本' : item.kind === 'image' ? '图片' : '数据'

const statusText = (item: AttachmentSummary) =>
  item.status === 'parsed' ? '解析成功' : item.status === 'saved' ? '已保存' : '解析失败'

const categoryText = (item: AttachmentSummary) =>
  item.category === 'diagram' ? '图表/公式类' : item.category === 'photo' ? '自然图像' : '类型待定'

// 视觉摘要状态：成功 / 失败 / 未配置 / 已有人工说明
const visionStatusText = (item: AttachmentSummary) => {
  switch (item.vision_status) {
    case 'success':
      return '视觉摘要已生成'
    case 'failed':
      return '视觉摘要失败'
    case 'skipped':
      return '已用人工说明'
    default:
      return '未配置视觉模型'
  }
}

const visionStatusClass = (item: AttachmentSummary) => {
  if (item.vision_status === 'success') return 'text-green-600'
  if (item.vision_status === 'failed') return 'text-red-600'
  return 'text-muted-foreground'
}

// 图片来源：上传 / pdf 第 N 页 / docx 内嵌
const sourceText = (item: AttachmentSummary) => {
  if (item.source === 'pdf') return `PDF 第 ${item.page ?? '?'} 页内嵌图`
  if (item.source === 'docx') return 'DOCX 内嵌图'
  return '独立上传'
}

const sizeText = (size: number) => {
  if (size >= 1024 * 1024) return `${(size / 1024 / 1024).toFixed(1)} MB`
  return `${Math.max(1, Math.round(size / 1024))} KB`
}

const parseAttachmentFiles = async () => {
  attachments.value = []
  attachmentWarnings.value = []
  parseError.value = ''
  imageDescriptions.value = {}
  if (!uploadedFiles.value.length) return

  parsing.value = true
  try {
    const res = await parseAttachments(uploadedFiles.value)
    const data = res.data
    attachments.value = data.attachments || []
    attachmentWarnings.value = data.warnings || []
    visionConfigured.value = data.vision_configured !== false
    const descriptions: Record<string, string> = {}
    for (const item of attachments.value) {
      if (item.kind === 'image')
        descriptions[item.filename] = item.description || item.vision_summary_text || ''
    }
    imageDescriptions.value = descriptions
  } catch (error) {
    console.error('附件解析失败:', error)
    parseError.value = '附件解析请求失败，可继续提交，服务端会在提交后再次解析'
  } finally {
    parsing.value = false
  }
}

// 提交失败提示（不再静默吞掉错误）
const submitError = ref('')

const toggleNoDataFile = () => {
  noDataFile.value = !noDataFile.value
  if (noDataFile.value) {
    uploadedFiles.value = []
    showUploadSuccess.value = false
    attachments.value = []
    attachmentWarnings.value = []
    parseError.value = ''
    imageDescriptions.value = {}
  }
}

// 提交任务
const showSubmitSuccess = ref(false)

const taskId = ref<string | null>(null)

// 添加 fileInput 的类型声明
const fileInput = ref<HTMLInputElement | null>(null)

const nextStep = () => {
  if (currentStep.value < 2)
    currentStep.value++
}

const prevStep = () => {
  if (currentStep.value > 1)
    currentStep.value--
}

// 修改文件上传处理
const handleFileUpload = async (event: Event) => {
  const input = event.target as HTMLInputElement
  if (input.files && input.files.length > 0) {
    uploadedFiles.value = Array.from(input.files)
    noDataFile.value = false
    showUploadSuccess.value = true // 显示提示
    setTimeout(() => {
      showUploadSuccess.value = false // 3秒后自动隐藏
    }, 1000)
    await parseAttachmentFiles()
  }
}

const router = useRouter()

const handleSubmit = async () => {
  submitError.value = ''
  try {
    // 只提交用户真正填写或改过的图片说明；未修改的视觉摘要交由服务端缓存复用
    const descriptions: Record<string, string> = {}
    const byName = new Map(attachments.value.map((item) => [item.filename, item]))
    for (const [filename, raw] of Object.entries(imageDescriptions.value)) {
      const description = (raw || '').trim()
      if (!description) continue
      const original = (byName.get(filename)?.vision_summary_text || '').trim()
      if (original && description === original) continue
      descriptions[filename] = description
    }

    const response = await submitModelingTask(
      {
        ques_all: question.value,
        // 选项值（国赛/美赛）转为后端 CompTemplate 枚举值
        comp_template: selectedOptions.value.template === '美赛' ? 'AMERICAN' : 'CHINA',
        format_output: selectedOptions.value.format,
        image_descriptions: descriptions,
      },
      noDataFile.value ? [] : uploadedFiles.value
    )

    taskId.value = response?.data?.task_id ?? null
    taskStore.addUserMessage(question.value)

    showSubmitSuccess.value = true
    setTimeout(() => {
      showSubmitSuccess.value = false // 3秒后自动隐藏
    }, 3000)
    router.push(`/task/${taskId.value}`)
    console.log('任务提交成功:', response?.data)
    // 这里可以添加跳转或状态更新逻辑
  } catch (error) {
    console.error('任务提交失败:', error)
    submitError.value = error instanceof Error ? error.message : '任务提交失败，请稍后重试'
  }
}
</script>

<template>
  <div class="w-full max-w-xl mx-auto relative">
    <!-- 使用 Alert 组件 -->
    <Transition name="fade">
      <div v-if="showUploadSuccess" class="fixed top-4 right-4 z-50">
        <Alert>
          <Rocket class="h-4 w-4" />
          <AlertTitle>文件上传成功！</AlertTitle>
          <AlertDescription>
            已成功上传 {{ uploadedFiles.length }} 个文件，请继续下一步操作。
          </AlertDescription>
        </Alert>
      </div>
    </Transition>

    <Transition name="fade">
      <div v-if="showSubmitSuccess" class="fixed top-4 right-4 z-50">
        <Alert>
          <Rocket class="h-4 w-4" />
          <AlertTitle>任务提交成功！</AlertTitle>
          <AlertDescription>
            任务提交成功，编号为：{{ taskId }}。
          </AlertDescription>
        </Alert>
      </div>
    </Transition>

    <div class="border rounded-lg shadow-sm">
      <!-- Step 1: File Upload -->
      <div v-if="currentStep === 1" class="p-6">
        <div
          class="border-2 border-dashed rounded-lg p-8 text-center hover:border-primary/50 transition-colors cursor-pointer"
          @click="() => fileInput?.click()">
          <input type="file" ref="fileInput" class="hidden" @change="handleFileUpload"
            accept=".pdf,.docx,.md,.txt,.csv,.xlsx,.png,.jpg,.jpeg" multiple>
          <div class="mx-auto w-12 h-12 rounded-full bg-primary/10 flex items-center justify-center">
            <FileUp class="w-6 h-6 text-primary" />
          </div>
          <div>
            <p class="text-lg font-medium">拖拽附件到此处或点击上传</p>
            <p class="text-sm text-muted-foreground mt-1">
              题目附件支持 .pdf, .docx, .md, .txt, .png, .jpg；数据文件支持 .csv, .xlsx（可多选）
            </p>
            <div v-if="uploadedFiles.length > 0" class="text-sm text-green-600 mt-1">
              已选择 {{ uploadedFiles.length }} 个文件，解析结果见下方
            </div>
            <div v-else-if="noDataFile" class="text-sm text-muted-foreground mt-1">
              已选择「本题无数据文件」，将直接进入题目输入
            </div>
          </div>
        </div>

        <!-- 附件解析状态 + 图片文字说明 -->
        <div v-if="uploadedFiles.length > 0" class="mt-4 space-y-2">
          <div class="flex items-center gap-2 text-sm text-muted-foreground">
            <span>附件列表</span>
            <span v-if="parsing">解析中…</span>
          </div>
          <div v-for="item in attachments" :key="item.filename"
            class="rounded-md border p-3 space-y-2 text-sm">
            <div class="flex items-center justify-between gap-2">
              <span class="font-medium truncate">{{ item.filename }}</span>
              <span class="text-xs text-muted-foreground">{{ kindText(item) }}</span>
              <span class="text-xs"
                :class="item.status === 'failed' ? 'text-red-600' : 'text-green-600'">
                {{ statusText(item) }}
              </span>
            </div>
            <p class="text-xs text-muted-foreground">
              {{ sizeText(item.size) }}
              <span v-if="item.kind === 'text'"> · 抽取 {{ item.text_chars }} 字<template
                  v-if="item.truncated">（已截断）</template></span>
              <template v-if="item.kind === 'image'">
                <span> · {{ categoryText(item) }} · {{ sourceText(item) }} · </span>
                <span :class="visionStatusClass(item)">{{ visionStatusText(item) }}</span>
                <span v-if="item.vision_model"> · {{ item.vision_model }}</span>
              </template>
              <span v-if="item.error"> · {{ item.error }}</span>
            </p>
            <div v-if="item.kind === 'image'" class="space-y-1">
              <p class="text-xs text-muted-foreground">
                {{ visionConfigured ? '下方为视觉摘要，可直接编辑；提交时以编辑后的文字为准，未修改则使用模型摘要' : '当前未配置视觉模型，请用文字描述图片内容（会进入建模与写作链路）' }}
              </p>
              <p v-if="item.vision_status === 'failed' && item.vision_error" class="text-xs text-red-600">
                视觉解析失败：{{ item.vision_error }}
              </p>
              <Textarea v-model="imageDescriptions[item.filename]"
                placeholder="例如：折线图，横轴为年份 2019-2023，纵轴为销量（吨），整体逐年上升"
                class="min-h-[60px]" />
            </div>
          </div>
          <div v-if="parseError">
            <Alert variant="destructive">
              <AlertTitle>附件解析未完成</AlertTitle>
              <AlertDescription>{{ parseError }}</AlertDescription>
            </Alert>
          </div>
          <div v-else-if="attachmentWarnings.length > 0">
            <Alert>
              <AlertTitle>附件提示</AlertTitle>
              <AlertDescription>
                <ul class="list-disc pl-4">
                  <li v-for="warning in attachmentWarnings" :key="warning">{{ warning }}</li>
                </ul>
              </AlertDescription>
            </Alert>
          </div>
          <p v-if="imageAttachments.length > 0 && !visionConfigured" class="text-xs text-muted-foreground">
            共 {{ imageAttachments.length }} 张题目图片，未填写说明的图片不会进入分析。
          </p>
        </div>
        <div class="mt-4 flex items-center justify-between">
          <Button variant="outline" size="sm" @click="toggleNoDataFile">
            {{ noDataFile ? '改为上传数据文件' : '本题无数据文件' }}
          </Button>
          <Button @click="nextStep" size="sm">
            下一步
          </Button>
        </div>
      </div>

      <!-- Step 2: Question Input -->
      <div v-if="currentStep === 2" class="p-6">
        <div class="space-y-4">
          <div class="space-y-1">
            <h4 class="text-sm font-medium mb-2">粘贴完整题目</h4>
            <Textarea v-model="question" placeholder="PDF 中完整题目背景和多个小问" class="min-h-[120px]" />
          </div>

          <div class="grid grid-cols-3 gap-3">
            <div v-for="item in selectConfig" :key="item.key">
              <Select v-model="selectedOptions[item.key.toLowerCase() as keyof typeof selectedOptions]"
                :defaultValue="item.options[0].toLowerCase()">
                <SelectTrigger class="h-9">
                  <SelectValue :placeholder="item.label" />
                </SelectTrigger>
                <SelectContent>
                  <SelectGroup>
                    <SelectLabel>{{ item.key }}</SelectLabel>
                    <SelectItem v-for="option in item.options" :key="option" :value="option.toLowerCase()">
                      {{ option }}
                    </SelectItem>
                  </SelectGroup>
                </SelectContent>
              </Select>
            </div>
          </div>
        </div>
        <div v-if="submitError" class="mt-3">
          <Alert variant="destructive">
            <AlertTitle>提交失败</AlertTitle>
            <AlertDescription>{{ submitError }}</AlertDescription>
          </Alert>
        </div>
        <div class="mt-4 flex justify-between">
          <Button variant="outline" @click="prevStep" size="sm">
            上一步
          </Button>
          <Button @click="handleSubmit" size="sm">
            开始分析
          </Button>
        </div>
      </div>
    </div>
  </div>
</template>