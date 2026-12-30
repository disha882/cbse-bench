import sys, pymupdf
for path in sys.argv[1:]:
    doc = pymupdf.open(path)
    print('\n' + '='*100)
    print(path, 'pages', doc.page_count)
    for i in range(min(3, doc.page_count)):
        print(f'--- page {i+1} ---')
        print(doc[i].get_text())
