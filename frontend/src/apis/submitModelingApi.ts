import request from "@/utils/request";

export interface AttachmentSummary {
	filename: string;
	suffix: string;
	size: number;
	kind: "text" | "image" | "data";
	status: "parsed" | "saved" | "failed";
	text_chars: number;
	truncated: boolean;
	category?: "diagram" | "photo" | "unknown" | null;
	is_question_image: boolean;
	description: string;
	// 图片来源：用户直接上传 / pdf 页面对象 / docx word/media
	source?: "upload" | "pdf" | "docx";
	page?: number | null;
	// 视觉模型摘要状态：成功 / 失败 / 未配置 / 已有人工说明而跳过
	vision_status?: "success" | "failed" | "unconfigured" | "skipped";
	vision_model?: string | null;
	vision_summary?: Record<string, unknown>;
	vision_summary_text?: string;
	vision_error?: string | null;
	error?: string | null;
	preview?: string;
}

export interface AttachmentParseResult {
	attachments: AttachmentSummary[];
	warnings: string[];
	vision_configured: boolean;
}

// 提交前解析题目附件，返回解析状态与图片启发式分类
export function parseAttachments(files: File[]) {
	const formData = new FormData();
	for (const file of files) {
		formData.append("files", file);
	}

	return request.post<AttachmentParseResult>("/attachments/parse", formData, {
		headers: {
			"Content-Type": "multipart/form-data",
		},
		timeout: 30000,
	});
}

export function submitModelingTask(
	problem: {
		ques_all: string;
		comp_template?: string;
		format_output?: string;
		// 图片文字描述：文件名 -> 说明，未配置视觉模型时作为图片内容输入
		image_descriptions?: Record<string, string>;
	},
	files?: File[],
) {
	const formData = new FormData();
	// 添加问题数据
	formData.append("ques_all", problem.ques_all);
	formData.append("comp_template", problem.comp_template || "CHINA");
	formData.append("format_output", problem.format_output || "Markdown");

	const descriptions = problem.image_descriptions || {};
	if (Object.keys(descriptions).length > 0) {
		formData.append("image_descriptions", JSON.stringify(descriptions));
	}

	// 添加文件（数据集与题目附件）
	for (const file of files || []) {
		formData.append("files", file);
	}

	return request.post<{
		task_id: string;
		status: string;
		attachments: AttachmentSummary[];
		warnings: string[];
		vision_configured: boolean;
	}>("/modeling", formData, {
		headers: {
			"Content-Type": "multipart/form-data",
		},
		timeout: 30000, // 添加超时设置
	});
}
