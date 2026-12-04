import cv2
import astar1


def main():
    image_path = "png/SuperPoint_main_Route_Test.png" #瀛樻斁浜屽€煎寲甯︾櫧鑹茶矾寰勭殑鍦板浘(鐢ㄤ簬璁゛*瀵昏矾)
    img = cv2.imread(image_path)
    image_path2 = "png/SuperPoint_main_Route.png" #瀛樻斁褰╄壊甯︾櫧鑹茶矾寰勭殑鍦板浘(鐢ㄤ簬鏄剧ず鍦板浘绐楀彛鐨勫彲瑙嗗寲)
    img2 = cv2.imread(image_path2)

    if img is None:
        print(f"閿欒锛氭棤娉曞姞杞藉浘鐗?'{image_path}'锛岃妫€鏌ユ枃浠惰矾寰勶紒")
        return

    # 淇濈暀鍘熷褰╄壊鍥惧儚鐢ㄤ簬褰╄壊鍦板浘绐楀彛
    original_color = img2.copy()
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    # astar1.py 0 = 鍙€氳鍖哄煙 | 1 = 闅滅鐗?
    _, binary_map = cv2.threshold(gray, 127, 1, cv2.THRESH_BINARY_INV)
    _, display_binary = cv2.threshold(gray, 127, 255, cv2.THRESH_BINARY)

    # 浜屽€煎湴鍥炬樉绀猴紙鐢ㄤ簬璺緞瑙勫垝锛?
    binary_display = cv2.cvtColor(display_binary, cv2.COLOR_GRAY2BGR)
    # 褰╄壊鍦板浘鏄剧ず锛堝師濮嬪僵鑹插浘鍍忥級
    color_display = original_color.copy()

    # ====== 缂╁皬绐楀彛澶у皬 ======
    # 鑾峰彇鍘熷鍥惧儚灏哄
    orig_h, orig_w = img.shape[:2]
    # 璁剧疆鏂扮獥鍙ｅ昂瀵镐负鍘熷浘鐨勪竴鍗?
    new_w = orig_w // 2
    new_h = orig_h // 2

    # 鍒涘缓绐楀彛骞惰缃负缂╁皬鍚庣殑灏哄
    #cv2.namedWindow('Binary Map', cv2.WINDOW_NORMAL)
    cv2.namedWindow('Color Map', cv2.WINDOW_NORMAL)
    #cv2.resizeWindow('Binary Map', new_w, new_h)
    cv2.resizeWindow('Color Map', new_w, new_h)
    # =============================

    # 褰撳墠鏄剧ず鐘舵€侊紙涓や釜绐楀彛鐙珛缁存姢锛?
    binary_current = binary_display.copy()
    color_current = color_display.copy()

    start, end = None, None
    state = 0  # 0=寰呰捣鐐? 1=寰呯粓鐐?
    path_to_draw = None
    draw_index = 0
    path_drawn = False

    # 璺緞缁樺埗鍙傛暟锛堜袱涓獥鍙ｄ娇鐢ㄤ笉鍚岄鑹蹭互澧炲己鍙鎬э級
    BINARY_PATH_COLOR = (0, 0, 255)  #
    COLOR_PATH_COLOR = (0, 0, 255)  #
    PATH_THICKNESS_BINARY = 8
    PATH_THICKNESS_COLOR = 8

    def draw_markers(img, start, end):
        """鍦ㄥ浘鍍忎笂缁樺埗璧风偣鍜岀粓鐐规爣璁帮紙閫氱敤鍑芥暟锛?""
        if start:
            x, y = start[1], start[0]
            cv2.circle(img, (x, y), 7, (0, 0, 255), -1)  # 绾㈣壊瀹炲績
            cv2.circle(img, (x, y), 9, (0, 0, 0), 2)  # 榛戣壊澶栨
        if end:
            x, y = end[1], end[0]
            cv2.circle(img, (x, y), 7, (0, 255, 0), -1)  # 缁胯壊瀹炲績
            cv2.circle(img, (x, y), 9, (0, 0, 0), 2)  # 榛戣壊澶栨

    def mouse_callback(event, x, y, flags, param):
        nonlocal start, end, state, binary_current, color_current, path_to_draw, draw_index, path_drawn

        if event != cv2.EVENT_LBUTTONDOWN:
            return

        # 杈圭晫妫€鏌?
        if not (0 <= y < binary_map.shape[0] and 0 <= x < binary_map.shape[1]):
            print("鐐瑰嚮浣嶇疆瓒呭嚭鍥惧儚鑼冨洿锛?)
            return

        # 楠岃瘉鐐瑰嚮浣嶇疆鏄惁鍦ㄥ彲閫氳鍖哄煙
        if binary_map[y, x] != 0:
            actual_val = gray[y, x]
            print(f"鏃犳晥鐐瑰嚮锛?x={x},y={y}) 浣嶄簬闅滅鍖猴紙鐏板害鍊?{actual_val}锛屽簲>127锛夛紝璇峰湪鐧借壊鍖哄煙鐐瑰嚮")
            # 瑙嗚鍙嶉锛堜袱涓獥鍙ｏ級
            for display_img, window_name in [(binary_current.copy(), 'Binary Map'),
                                             (color_current.copy(), 'Color Map')]:
                cv2.rectangle(display_img, (max(0, x - 8), max(0, y - 8)),
                              (min(display_img.shape[1], x + 8), min(display_img.shape[0], y + 8)), (0, 0, 255), 2)
            #cv2.imshow('Binary Map', binary_current)
            cv2.imshow('Color Map', color_current)
            cv2.waitKey(150)
            return

        if state == 0:  # 璁剧疆璧风偣
            start = (y, x)
            state = 1
            print(f"璧风偣璁剧疆鎴愬姛 | 鍧愭爣(x={x},y={y}) | 鐏板害鍊?{gray[y, x]}")

            # 鏇存柊涓や釜绐楀彛鐨勬樉绀?
            #binary_current = binary_display.copy()
            color_current = color_display.copy()
            #draw_markers(binary_current, start, end)
            draw_markers(color_current, start, end)
            #cv2.imshow('Binary Map', binary_current)
            cv2.imshow('Color Map', color_current)

        elif state == 1:  # 璁剧疆缁堢偣
            if (y, x) == start:
                print("缁堢偣涓嶈兘涓庤捣鐐归噸鍚堬紒")
                return
            end = (y, x)
            state = 2
            print(f"缁堢偣璁剧疆鎴愬姛 | 鍧愭爣(x={x},y={y})")

            # ====== 鍦ㄤ袱涓獥鍙ｆ案涔呮樉绀虹粓鐐规爣璁?======
            #binary_current = binary_display.copy()
            color_current = color_display.copy()
            #draw_markers(binary_current, start, end)
            draw_markers(color_current, start, end)
            #cv2.imshow('Binary Map', binary_current)
            cv2.imshow('Color Map', color_current)

            # ====== 璁＄畻璺緞锛堝湪涓诲惊鐜腑閫愭缁樺埗锛?======
            print("璁＄畻璺緞涓?")
            path, duration = astar1.method(binary_map, start, end, hchoice=1)

            if not path or path == 0 or len(path) < 2:
                print("璺緞瑙勫垝澶辫触锛佹鏌ュ師鍥狅細")
                print(" 1. 璧风偣/缁堢偣鏄惁鍦ㄨ繛閫氬尯鍩熷唴锛?)
                print(" 2. 鏄惁瀛樺湪鐙獎閫氶亾锛坅star.py鐨刡locked鍑芥暟浼氶樆鎸℃枩绌匡級锛?)

                # 鍦ㄤ袱涓獥鍙ｆ樉绀哄け璐ユ彁绀?
                for display_img, window_name in [(binary_current, 'Binary Map'), (color_current, 'Color Map')]:
                    result = display_img.copy()
                    cv2.putText(result, "NO PATH FOUND", (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)
                    cv2.imshow(window_name, result)
            else:
                print(f"璺緞瑙勫垝鎴愬姛 | 璺緞鐐规暟: {len(path)} | 鑰楁椂: {duration:.4f}s")

                # ====== 灏嗚矾寰勫啓鍏xt鏂囦欢 ======
                with open('path_result.txt', 'w') as f:
                    for (y, x) in path:
                        # 灏嗗潗鏍囧啓鎴?x,y)鏍煎紡锛堝厛x鍚巠锛岀鍚堝父瑙勫潗鏍囪〃绀猴級
                        f.write(f"{x},{y}\n")
                print("璺緞宸蹭繚瀛樺埌path_result.txt")

                # 淇濆瓨璺緞鐢ㄤ簬閫愭缁樺埗锛堜袱涓獥鍙ｅ悓姝ワ級
                path_to_draw = path
                draw_index = 0
                path_drawn = False

    # 鍚姩鎻愮ず
    print("=" * 50)
    print("宸﹂敭鐐瑰嚮璁剧疆璧风偣鍜岀粓鐐?)
    print("绯荤粺鑷姩璁＄畻骞堕€愭缁樺埗璺緞")
    print("Binary Map: 浜屽€煎湴鍥?")
    print("Color Map: 鍘熷褰╄壊鍦板浘 ")
    print("鎸?R 閲嶇疆 | 鎸?ESC 閫€鍑?)
    print("鎻愮ず锛氬湪浠讳竴绐楀彛鐐瑰嚮鍧囧彲璁剧疆鐐逛綅")
    print("闂鎺掓煡锛氳嫢璺緞澶辫触锛岃妫€鏌ヨ捣鐐?缁堢偣鏄惁琚殰纰嶅畬鍏ㄥ寘鍥?)
    print("=" * 50)

    # 鍒濆鏄剧ず锛堜娇鐢ㄧ缉灏忓悗鐨勭獥鍙ｏ級
    #cv2.imshow('Binary Map', binary_display)
    cv2.imshow('Color Map', color_display)

    # 璁剧疆榧犳爣鍥炶皟
    #cv2.setMouseCallback('Binary Map', mouse_callback)
    cv2.setMouseCallback('Color Map', mouse_callback)

    # 涓诲惊鐜?
    while True:
        key = cv2.waitKey(1) & 0xFF  # 40ms 鈮?25fps锛屾祦鐣呭姩鐢?

        if key == 27:  # ESC
            print("\n绋嬪簭閫€鍑?)
            break
        elif key in (ord('r'), ord('R')):  # 閲嶇疆
            start, end, state = None, None, 0
            path_to_draw = None
            draw_index = 0
            path_drawn = False
            #binary_current = binary_display.copy()
            color_current = color_display.copy()
            #cv2.imshow('Binary Map', binary_display)
            cv2.imshow('Color Map', color_display)
            print("\n鐣岄潰宸查噸缃紝璇峰湪鐧借壊鍙€氳鍖哄煙閲嶆柊璁剧疆璧风偣")

        # ====== 鍚屾閫愭缁樺埗璺緞鍒颁袱涓獥鍙?======
        if path_to_draw is not None and not path_drawn and draw_index < len(path_to_draw):
            # 鑾峰彇褰撳墠鐐癸紙娉ㄦ剰锛歛star杩斿洖鐨勬槸(y,x)鏍煎紡锛?
            curr_y, curr_x = path_to_draw[draw_index]

            # 濡傛灉涓嶆槸绗竴涓偣锛岀粯鍒剁嚎娈?
            if draw_index > 0:
                prev_y, prev_x = path_to_draw[draw_index - 1]

                # 鍦ㄤ簩鍊煎湴鍥剧獥鍙ｇ粯鍒?
                #cv2.line(binary_current, (prev_x, prev_y), (curr_x, curr_y), BINARY_PATH_COLOR, PATH_THICKNESS_BINARY)

                # 鍦ㄥ僵鑹插湴鍥剧獥鍙ｇ粯鍒?
                cv2.line(color_current, (prev_x, prev_y), (curr_x, curr_y), COLOR_PATH_COLOR, PATH_THICKNESS_COLOR)

            # 鏇存柊缁樺埗绱㈠紩
            draw_index += 10

            # 妫€鏌ユ槸鍚︾粯鍒跺畬鎴?
            if draw_index >= len(path_to_draw):
                path_drawn = True
                print(f"璺緞缁樺埗瀹屾垚 鎬婚暱搴? {len(path_to_draw)} 涓妭鐐?)

            # 鍚屾鏇存柊涓や釜绐楀彛
            #cv2.imshow('Binary Map', binary_current)
            cv2.imshow('Color Map', color_current)

    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
