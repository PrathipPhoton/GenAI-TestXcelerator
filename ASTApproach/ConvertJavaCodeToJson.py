import os
import json
import javalang
from pathlib import Path

def node_to_dict(node):
    if hasattr(node, 'attrs'):
        result = {
            'type': node.__class__.__name__,
            'attributes': {},
        }
        for attr in node.attrs:
            value = getattr(node, attr)
            if isinstance(value, list):
                result['attributes'][attr] = [
                    node_to_dict(v) if hasattr(v, 'attrs') else v
                    for v in value
                ]
            elif hasattr(value, 'attrs'):
                result['attributes'][attr] = node_to_dict(value)
            else:
                result['attributes'][attr] = value
        return result
    elif isinstance(node, list):
        return [node_to_dict(n) for n in node]
    else:
        return node

def java_to_json_ast(java_code):
    try:
        tree = javalang.parse.parse(java_code)
        return node_to_dict(tree)
    except javalang.parser.JavaSyntaxError as e:
        return {"error": f"Syntax error in Java code: {str(e)}"}

src_folder = Path("Input_Proj/web-automation/src")
java_asts = {}

print("Exists:", os.path.exists(src_folder))
print("Is Directory:", os.path.isdir(src_folder))


for root, dirs, files in os.walk(src_folder):
    print(f" Scanning: {root}")
    print(f" Subfolders: {dirs}")
    print(f" Files: {files}")
    for file in files:
        if file.endswith('.java'):
            file_path = os.path.join(root, file)
            print(f" Found Java file: {file_path}")
            with open(file_path, 'r', encoding='utf-8') as f:
                java_code = f.read()
                ast = java_to_json_ast(java_code)
                java_asts[file_path] = ast

output_path = '/Output/GTFProject.json'
def safe_default(o):
    if isinstance(o, set):
        return sorted(o)
    if isinstance(o, tuple):
        return list(o)
    if hasattr(o, 'attrs'):
        # Just in case a raw javalang node slipped through
        return node_to_dict(o)
    # Fallback for anything else (positions, etc.)
    return str(o)

with open(output_path, 'w', encoding='utf-8') as out_file:
    json.dump(java_asts, out_file, indent=2, ensure_ascii=False, default=safe_default)

print(f"All Java ASTs have been saved to: {output_path}")